"""Optional inference runner for frozen governed-metric decision repetitions.
Defaults to offline preflight; live inference requires explicit billing approval.
A durable journal spans all runs; Review uses only the current validated candidate.
"""
from __future__ import annotations

import argparse
import base64
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import urllib.request

import wire_plan as plan
import codec

D = Decimal
ZERO = D("0")
RATE_IN = D("2.50")  # conservative: no cache discount, 5-minute write rate
RATE_OUT = D("10.00")
ENDPOINT = {
    "openai": "https://api.openai.com/v1/responses",
    "anthropic": "https://api.anthropic.com/v1/messages",
    "qwen": "http://127.0.0.1:8080/v1/chat/completions",
}
MAX_REQUESTS = 5  # original combined request ceiling (including format repair)
MAX_MISSING = 3


class Interrupted(RuntimeError):
    """Unknown response; retain reservation and resume only after operator check."""


class BudgetStop(RuntimeError):
    """Stop before sending an unaffordable request."""


def reserve(model, body):
    cap = body.get("max_output_tokens", body.get("max_tokens"))
    plan.require(type(cap) is int and cap in (1200, 2400), "unexpected output cap")
    tokens = len(plan.compact(body)) + 4096
    plan.require(tokens <= 100000, "request exceeds original reservation envelope")
    return ZERO if model == "qwen" else (D(tokens)*RATE_IN + D(cap)*RATE_OUT)/D(1000000)


def settle(model, raw, bound, cap):
    if model == "qwen":
        return ZERO
    try:
        doc = json.loads(raw)
    except (ValueError, UnicodeError):
        return bound
    usage = doc.get("usage") if isinstance(doc, dict) else None
    if not isinstance(usage, dict) or not {"input_tokens", "output_tokens"} <= usage.keys():
        return bound
    if (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0):
        raise RuntimeError("unreviewed one-hour cache pricing")
    fields = ["input_tokens", "output_tokens"]
    if model == "anthropic":
        fields += ["cache_creation_input_tokens", "cache_read_input_tokens"]
    vals = [usage.get(k, 0) for k in fields]
    plan.require(all(type(v) is int and v >= 0 for v in vals) and vals[1] <= cap,
                 "invalid usage counters")
    charged = (D(vals[0] + sum(vals[2:]))*RATE_IN + D(vals[1])*RATE_OUT)/D(1000000)
    plan.require(charged <= bound, "usage exceeded reservation; stop for review")
    return charged


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_transport(model, body, *, api_key):
    """Fixed endpoints only; not invoked by default or offline tests."""
    if model != "qwen" and not api_key:
        raise RuntimeError("missing provider API key")
    headers = {"Content-Type": "application/json"}
    if model == "anthropic":
        headers.update({"x-api-key": api_key, "anthropic-version": "2023-06-01"})
    elif api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(ENDPOINT[model], data=plan.compact(body), headers=headers, method="POST")
    # Do not retain headers/credentials or exception bodies; unknown charges are reserved.
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=600 if model == "qwen" else 180) as response:
        return response.read()


@dataclass
class Cell:
    requests: list = field(default_factory=list)
    responses: dict = field(default_factory=dict)
    output: dict | None = None
    invalid: list = field(default_factory=list)
    terminal: str | None = None

    @property
    def done(self):
        return self.output is not None or self.terminal is not None

    @property
    def missing(self):
        return len(self.requests) - len(self.responses)


class Journal:
    """Append+fsync every wire event; lock across all provider runs and resumes.

    Replay verifies chain, root identity, every request body and settlement.
    An observed response is written BEFORE validating it. Invalid usage or
    model identity blocks future resume rather than causing a semantic retry.
    """
    def __init__(self, root, manifest, sources):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / ".lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.sources = sources
            self.manifest = manifest
            self.runs = {r["id"]: r for r in manifest["runs"]}
            self.cells = {}
            self.spend = {m: ZERO for m in plan.MODELS}
            self.prev = "0"*64
            self.path = self.root / "events.jsonl"
            identity = {"plan_sha256": plan.sha(plan.compact(manifest)),
                        "runner_sha256": plan.sha(Path(__file__).read_bytes()),
                        "codec_sha256": plan.sha(Path(codec.__file__).read_bytes()),
                        "planner_sha256": plan.sha(Path(plan.__file__).read_bytes())}
            identity_path = self.root / "identity.json"
            if not identity_path.exists():
                plan.require(not self.path.exists(), "journal without identity")
                with identity_path.open("x") as f:
                    json.dump(identity, f, sort_keys=True)
                    f.flush(); os.fsync(f.fileno())
            plan.require(json.loads(identity_path.read_text()) == identity, "evidence root identity drift")
            if self.path.exists():
                for line in self.path.read_bytes().splitlines():
                    record = json.loads(line)
                    self._replay(record)
        except BaseException:
            self.lock.close()
            raise

    def close(self):
        self.lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def scenario_ids(self, run):
        return self.runs[run].get("scenario_ids", self.manifest["scenario_ids"])

    def cell(self, key):
        run, sid, route = key
        plan.require(run in self.runs and sid in self.scenario_ids(run)
                     and route in self.runs[run]["routes"], "cell outside frozen matrix")
        return self.cells.setdefault(key, Cell())

    def root_wire(self, key):
        run, sid, route = key
        desc = self.runs[run]
        model = desc["model"]
        _, wires, templates, _ = self.sources[desc.get("source", model)]
        if route == "B2":
            return plan.interpreter_wire(model, wires[route][sid], sensitivity=desc["interpreter_cap"] == 2400)
        if route == "B4":
            return wires[route][sid]
        b2 = self.cell((run, sid, "B2"))
        plan.require(b2.done, "Review before interpreter terminal outcome")
        if b2.output is None:
            return None
        candidate = codec.freeze_b2_candidate(b2.output)
        return plan.review_wire(model, templates[route], wires["B4"][sid], candidate=candidate)

    def current_wire(self, key):
        model = self.runs[key[0]]["model"]
        c = self.cell(key)
        body = self.root_wire(key)
        if body is not None and c.invalid:
            body = codec.repair_wire(model, body, key[2], c.invalid[0])
        return body

    def exhaustion(self, key):
        c = self.cell(key)
        if self.root_wire(key) is None:
            return "dependency_failure"
        if c.missing > MAX_MISSING or len(c.requests) >= MAX_REQUESTS:
            return "transport_exhausted"
        return None

    def _replay(self, record):
        rec = dict(record)
        digest = rec.pop("hash")
        plan.require(rec["prev"] == self.prev and plan.sha(plan.compact(rec)) == digest, "journal chain mismatch")
        key = tuple(rec["cell"])
        c = self.cell(key)
        model = self.runs[key[0]]["model"]
        kind = rec["kind"]
        plan.require(not c.done, "event after terminal outcome")
        if kind == "request":
            plan.require(self.exhaustion(key) is None, "request after exhaustion")
            body = self.current_wire(key)
            plan.require(body is not None and rec["raw"] == b64(plan.compact(body)), "request mismatch")
            bound = reserve(model, body)
            plan.require(D(rec["reserve"]) == bound and rec["call"] == len(c.requests), "reservation/call mismatch")
            if self.spend[model] + bound > D(self.manifest["aggregate_budget_usd"][model]):
                raise BudgetStop("aggregate provider budget exhausted")
            self.spend[model] += bound
            c.requests.append((bound, body))
        elif kind == "response":
            i = rec["call"]
            plan.require(type(i) is int and i == len(c.requests)-1 and i not in c.responses,
                         "response without current unique request")
            bound, body = c.requests[i]
            raw = unb64(rec["raw"])
            # Observed bytes are already durable. Accounting/identity errors block resume.
            charged = settle(model, raw, bound, body.get("max_tokens", body.get("max_output_tokens")))
            self.spend[model] -= bound - charged
            c.responses[i] = raw
            try:
                c.output = codec.parse_response(model, raw, key[2]).output
            except codec.FORMAT_ERRORS:
                c.invalid.append(raw)
                if len(c.invalid) == 2:
                    c.terminal = "invalid_output"
        elif kind == "terminal":
            expected = self.exhaustion(key)
            plan.require(expected and rec["reason"] == expected, "unsupported terminal state")
            c.terminal = expected
        else:
            raise ValueError("unknown journal event")
        self.prev = digest

    def append(self, key, kind, **fields):
        record = {"prev": self.prev, "cell": list(key), "kind": kind,
                  "recorded_utc": datetime.now(timezone.utc).isoformat(), **fields}
        record["hash"] = plan.sha(plan.compact(record))
        # Requests: validate and reserve BEFORE journaling; responses: persist observed
        # evidence BEFORE replay parsing/settling. Never transmit an unjournaled request.
        if kind != "response":
            self._replay(record)
        with self.path.open("ab") as f:
            f.write(plan.compact(record) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        if kind == "response":
            self._replay(record)


def b64(raw):
    return base64.b64encode(raw).decode("ascii")


def unb64(txt):
    return base64.b64decode(txt, validate=True)


def execute_cell(journal, key, transport):
    c = journal.cell(key)
    model = journal.runs[key[0]]["model"]
    while not c.done:
        failure = journal.exhaustion(key)
        if failure:
            journal.append(key, "terminal", reason=failure)
            break
        if getattr(journal, "before_request", None):
            journal.before_request()
        body = journal.current_wire(key)
        call = len(c.requests)
        journal.append(key, "request", raw=b64(plan.compact(body)), reserve=str(reserve(model, body)), call=call)
        try:
            raw = transport(model, body)
        except Exception:
            # Deliberately omit exception details; reservation is retained on disk.
            raise Interrupted("transport interrupted; restore connection before resume") from None
        plan.require(isinstance(raw, bytes), "transport must return raw bytes")
        journal.append(key, "response", raw=b64(raw), call=call)
    return c.output


def execute_run(journal, run_id, transport):
    desc = journal.runs[run_id]
    for sid in journal.scenario_ids(run_id):
        for route in desc["routes"]:
            execute_cell(journal, (run_id, sid, route), transport)
    return summarize(journal, run_id)


def summarize(journal, run_id):
    desc = journal.runs[run_id]
    rows = []
    for sid in journal.scenario_ids(run_id):
        row = {"scenario_id": sid, "routes": {}}
        for route in desc["routes"]:
            c = journal.cell((run_id, sid, route))
            row["routes"][route] = {"output": c.output, "failure": c.terminal,
                                    "attempts": len(c.requests), "invalid": len(c.invalid),
                                    "missing": c.missing}
        rows.append(row)
    return {"run": run_id, "model": desc["model"], "rows": rows,
            "complete": all(journal.cell((run_id, s, r)).done
                            for s in journal.scenario_ids(run_id) for r in desc["routes"]),
            "aggregate_reserved_or_settled_usd": str(journal.spend[desc["model"]])}



def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--run", required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--confirm-billing", action="store_true")
    p.add_argument("--confirm-rate-ceiling", action="store_true",
                   help="Confirm current hosted prices are no higher than the accounting rates")
    p.add_argument("--confirm-rental-stop", action="store_true")
    p.add_argument("--snapshot", type=Path, help="Verified local Qwen snapshot")
    p.add_argument("--deadline-utc", help="Required local GPU rental deadline (ISO-8601 with offset)")
    p.add_argument("--evidence-root", type=Path)
    p.add_argument("--resume", action="store_true",
                   help="Acknowledge retained reservations and possible prior charges")
    args = p.parse_args(argv)
    manifest, sources = plan.load_inputs()
    runs = {r["id"]: r for r in manifest["runs"]}
    if args.run not in runs:
        p.error("choose a frozen run: " + ", ".join(runs))
    desc = runs[args.run]
    model = desc["model"]
    if not args.execute:
        print(json.dumps({"mode": "offline preflight", "run": desc,
                          "input_commitment": manifest["input_commitment"],
                          "provider_budget_usd": manifest["aggregate_budget_usd"][model],
                          "new_inference_calls": 0}, indent=2))
        return
    if not args.confirm_billing or not args.evidence_root:
        p.error("live execution requires --confirm-billing and --evidence-root")
    root = args.evidence_root.resolve()
    if root == plan.ROOT or plan.ROOT in root.parents:
        p.error("use an evidence root outside the released checkout")
    if (root / "identity.json").exists() and not args.resume:
        p.error("existing evidence root: use --resume after reviewing prior charges")
    deadline = None
    tokenizer = None
    if model == "qwen":
        if not args.confirm_rental_stop or not args.deadline_utc or not args.snapshot:
            p.error("Qwen requires --snapshot, a rental deadline and explicit operator shutdown confirmation")
        deadline = datetime.fromisoformat(args.deadline_utc.replace("Z", "+00:00"))
        if deadline.tzinfo is None:
            p.error("deadline must include UTC offset")
        import qwen_runtime
        if datetime.now(timezone.utc) >= deadline:
            p.error("GPU deadline has passed")
        tokenizer, runtime = qwen_runtime.verify(args.snapshot)
        qwen_runtime.get_server_model()
        print(json.dumps({"qwen_runtime":runtime},sort_keys=True))
        api_key = None
    else:
        if not args.confirm_rate_ceiling:
            p.error("verify current provider pricing before confirming the accounting ceiling")
        api_key = os.environ.get({"openai":"OPENAI_API_KEY","anthropic":"ANTHROPIC_API_KEY"}[model])
        if not api_key:
            p.error("provider API key missing from environment")
    from datetime import timedelta
    def before_request():
        if deadline and datetime.now(timezone.utc) + timedelta(minutes=30) >= deadline:
            raise RuntimeError("GPU deadline buffer reached")
    def transport(m, body):
        if tokenizer is not None:
            qwen_runtime.check_context(tokenizer,body)
        return http_transport(m, body, api_key=api_key)
    if deadline and datetime.now(timezone.utc) + timedelta(minutes=30) >= deadline:
        p.error("GPU deadline buffer reached")
    with Journal(root, manifest, sources) as j:
        j.before_request = before_request
        result = execute_run(j, args.run, transport)
        path = root / (args.run + ".json")
        if path.exists():
            old = json.loads(path.read_text())
            strip = lambda d: {k:v for k,v in d.items() if k != "aggregate_reserved_or_settled_usd"}
            plan.require(strip(old) == strip(result), "existing report mismatch")
        else:
            tmp = path.with_suffix(".tmp")
            with tmp.open("w") as stream:
                json.dump(result, stream, sort_keys=True)
                stream.flush(); os.fsync(stream.fileno())
            os.replace(tmp, path)
        print("Completed report:", path)

if __name__ == "__main__":
    main()
