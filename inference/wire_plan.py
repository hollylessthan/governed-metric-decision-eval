"""Load exact frozen holdout request templates and synthetic inputs offline."""
from __future__ import annotations
from copy import deepcopy
import hashlib
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
MODELS = ("qwen", "openai", "anthropic")
ROUTES = ("B2", "B4", "B5")
CAPS = {"qwen": 15, "openai": 15, "anthropic": 30}
SENSITIVITY_CAP = 2400
CANDIDATE_FIELDS = frozenset((
    "calendar_kind", "certification_requirement", "dimensions", "end_year",
    "entity_path", "metric_ref", "row_scope", "start_year", "target_currency",
    "temporal_operation", "version_hint",
))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compact(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()


def user_text(model, body):
    if model == "openai":
        return body["input"][1]["content"][0]["text"]
    return body["messages"][0 if model == "anthropic" else 1]["content"]


def set_user_text(model, body, text):
    if model == "openai":
        body["input"][1]["content"][0]["text"] = text
    else:
        body["messages"][0 if model == "anthropic" else 1]["content"] = text


def input_envelope(model, body):
    return json.loads(user_text(model, body))


def request_template(model, body):
    copied = deepcopy(body)
    set_user_text(model, copied, "")
    return copied


def review_wire(model, template, direct_wire, *, candidate):
    """Build Review using the current run's validated B2 candidate (required).

    Structural guard only; the future transport runner must use the original
    parser/validator before calling this function. No historical-candidate
    substitution is permitted by the planned live-call contract.
    """
    require(isinstance(candidate, dict) and set(candidate) == CANDIDATE_FIELDS,
            "B5 requires a complete validated B2 candidate")
    new = deepcopy(template)
    direct = input_envelope(model, direct_wire)
    require(set(direct) == {"case", "output_schema", "system_input"},
            "unexpected direct input schema")
    # Template keeps the original B5 action output schema (not B2's).
    user = {"case": direct["case"], "output_schema": direct["output_schema"],
            "system_input": dict(direct["system_input"], shared_candidate=candidate)}
    require("shared_candidate" not in direct["system_input"], "direct already contains a candidate")
    set_user_text(model, new, json.dumps(user, sort_keys=True, ensure_ascii=False))
    return new


def interpreter_wire(model, original, *, sensitivity=False):
    body = deepcopy(original)
    if sensitivity:
        require(model == "anthropic", "sensitivity is Anthropic B2 only")
        require(body["max_tokens"] == 1200, "unexpected original cap")
        body["max_tokens"] = SENSITIVITY_CAP
    return body


def verify_settings(model, wire):
    if model == "openai":
        require(wire["model"] == "gpt-6.1-sol" and wire["max_output_tokens"] == 1200
                and wire["reasoning"] == {"effort": "low"}, "OpenAI settings drift")
    elif model == "anthropic":
        require(wire["model"] == "claude-sonnet-5" and wire["max_tokens"] == 1200
                and wire["output_config"]["effort"] == "high", "Anthropic settings drift")
    else:
        require(wire["model"] == "Qwen/Qwen3.5-27B" and wire["max_tokens"] == 1200
                and wire["temperature"] == 0 and wire["top_p"] == 1 and wire["seed"] == 0
                and wire["chat_template_kwargs"] == {"enable_thinking": False}, "Qwen settings drift")



def load_inputs():
    index_path = ROOT / "inference/inputs/index.json"
    index = json.loads(index_path.read_text())
    manifest = index["plan"]
    ids = manifest["scenario_ids"]
    require(len(ids) == len(set(ids)) == 120, "cohort drift")
    require(manifest["planned_cells"] == 3480, "matrix drift")
    texts = {}
    for name, digest in index["chunks"].items():
        require(Path(name).name == name, "invalid chunk name")
        raw = (index_path.parent / name).read_bytes()
        require(sha(raw) == digest, "input chunk drift")
        for key, value in json.loads(raw).items():
            require(key not in texts and sha(value.encode()) == key, "text commitment drift")
            texts[key] = value
    sources = {}
    for model in MODELS:
        spec = index["models"][model]
        templates = spec["templates"]
        require(set(templates) == set(ROUTES), "route drift")
        wires = {r: {} for r in ROUTES}
        for route in ROUTES:
            verify_settings(model, templates[route])
            require(sha(compact(templates[route])) == spec["template_sha256"][route], "template drift")
        for route in ("B2", "B4"):
            require(set(spec["roots"][route]) == set(ids), "root coverage drift")
            for sid in ids:
                entry = spec["roots"][route][sid]
                body = deepcopy(templates[route])
                set_user_text(model, body, texts[entry["text_sha256"]])
                require(sha(compact(body)) == entry["wire_sha256"], "root wire drift")
                require(input_envelope(model, body)["case"]["scenario_id"] == sid, "case drift")
                wires[route][sid] = body
        for sid in ids:
            b2, b4 = (input_envelope(model, wires[k][sid]) for k in ("B2","B4"))
            require(b2["case"] == b4["case"] and b2["system_input"] == b4["system_input"]
                    and "shared_candidate" not in b2["system_input"], "case or candidate drift")
        sources[model] = (ids, wires, templates, [])
    manifest["input_commitment"] = sha(index_path.read_bytes())
    return manifest, sources
