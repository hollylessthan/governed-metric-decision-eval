import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "inference"))
import wire_plan as plan
import runner as runner
import codec as codec

CANDIDATE = {"metric_ref": "fixture", "dimensions": [], "start_year": None, "end_year": None,
             "version_hint": None, "entity_path": [], "temporal_operation": None,
             "calendar_kind": "calendar", "target_currency": None, "row_scope": None,
             "certification_requirement": None}


def reply(model, out, *, model_id=None):
    text = json.dumps(out)
    doc = {"model": model_id or codec.MODELS[model], "usage": {"input_tokens": 100, "output_tokens": 50}}
    if model == "openai":
        doc["output_text"] = text
    elif model == "anthropic":
        doc["content"] = [{"type": "text", "text": text}]
    else:
        doc["choices"] = [{"finish_reason": "stop", "message": {"content": text}}]
    return plan.compact(doc)


class RunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest, cls.sources = plan.load_inputs()
        cls.sid = cls.manifest["scenario_ids"][0]

    def fixture(self, root, **kw):
        return runner.Journal(root, kw.get("manifest", self.manifest), self.sources)

    def test_projected_wire_coverage(self):
        self.assertEqual(sum(len(wires[r]) for _, wires, _, _ in self.sources.values() for r in ("B2","B4")), 720)

    def test_full_mock_run_and_no_replay_calls(self):
        calls = []
        def transport(model, body):
            u = plan.input_envelope(model, body)
            s = u["system_input"]
            calls.append(body)
            if "shared_candidate" in s:
                self.assertEqual(s["shared_candidate"], CANDIDATE)
                return reply(model, {"action": "clarify"})
            return reply(model, {"action": "reject"})
        with tempfile.TemporaryDirectory() as root:
            with self.fixture(root) as j:
                # Avoid inferring schema via user payload in fixture, select exact root template.
                def by_wire(model, body):
                    sid = plan.input_envelope(model, body)["case"]["scenario_id"]
                    if body == self.sources[model][1]["B2"][sid]:
                        calls.append(body)
                        return reply(model, {"decision": "execute", "candidate": CANDIDATE, "confidence": 0.8})
                    return transport(model, body)
                result = runner.execute_run(j, "openai-repeat-1", by_wire)
                self.assertTrue(result["complete"])
                self.assertEqual(len(calls), 360)
                self.assertEqual(len(result["rows"]), 120)
                spent = j.spend["openai"]
            with self.fixture(root) as j:
                def forbidden(*_):
                    self.fail("completed cell must not reissue")
                self.assertTrue(runner.execute_run(j, "openai-repeat-1", forbidden)["complete"])
                self.assertEqual(j.spend["openai"], spent)

    def test_failed_interpreter_blocks_review_after_one_repair(self):
        with tempfile.TemporaryDirectory() as root, self.fixture(root) as j:
            b2 = ("anthropic-repeat-1", self.sid, "B2")
            b5 = ("anthropic-repeat-1", self.sid, "B5")
            calls = []
            def bad(model, body):
                calls.append(body)
                return reply(model, {"action": "reject"})  # wrong schema for B2
            self.assertIsNone(runner.execute_cell(j, b2, bad))
            self.assertEqual(j.cell(b2).terminal, "invalid_output")
            self.assertEqual(len(calls), 2)
            self.assertIn("FORMAT REPAIR ONLY", calls[1]["system"])
            self.assertIsNone(runner.execute_cell(j, b5, bad))
            self.assertEqual(j.cell(b5).terminal, "dependency_failure")
            self.assertEqual(len(calls), 2)

    def test_unknown_response_reserved_and_resume_bounded(self):
        key = ("openai-repeat-1", self.sid, "B4")
        with tempfile.TemporaryDirectory() as root:
            with self.fixture(root) as j:
                def down(*_):
                    raise OSError("do not record credentials")
                with self.assertRaises(runner.Interrupted):
                    runner.execute_cell(j, key, down)
                retained = j.spend["openai"]
                self.assertGreater(retained, 0)
            with self.fixture(root) as j:
                self.assertEqual(j.spend["openai"], retained)
                runner.execute_cell(j, key, lambda m, _: reply(m, {"action": "reject"}))
                self.assertEqual(j.cell(key).missing, 1)
                self.assertGreater(j.spend["openai"], retained)

    def test_multiple_repeat_budget_is_shared(self):
        from copy import deepcopy
        manifest = deepcopy(self.manifest)
        bound = runner.reserve("openai", self.sources["openai"][1]["B4"][self.sid])
        manifest["aggregate_budget_usd"]["openai"] = str(bound)
        with tempfile.TemporaryDirectory() as root, self.fixture(root, manifest=manifest) as j:
            first = ("openai-repeat-1", self.sid, "B4")
            second = ("openai-repeat-2", self.sid, "B4")
            with self.assertRaises(runner.Interrupted):
                runner.execute_cell(j, first, lambda *_: (_ for _ in ()).throw(OSError()))
            with self.assertRaises(runner.BudgetStop):
                runner.execute_cell(j, second, lambda *_: self.fail("budget leak"))

    def test_model_mismatch_is_durable_and_fails_closed(self):
        key = ("anthropic-repeat-1", self.sid, "B4")
        with tempfile.TemporaryDirectory() as root:
            with self.fixture(root) as j:
                with self.assertRaisesRegex(RuntimeError, "served model"):
                    runner.execute_cell(j, key, lambda m, _: reply(m, {"action": "reject"}, model_id="wrong"))
            with self.assertRaisesRegex(RuntimeError, "served model"):
                self.fixture(root)

    def test_tampered_journal_rejected(self):
        key = ("openai-repeat-1", self.sid, "B4")
        with tempfile.TemporaryDirectory() as root:
            with self.fixture(root) as j:
                runner.execute_cell(j, key, lambda m, _: reply(m, {"action": "reject"}))
            path = Path(root)/"events.jsonl"
            records = path.read_text().splitlines()
            row = json.loads(records[0]); row["reserve"] = "0"
            records[0] = json.dumps(row)
            path.write_text("\n".join(records)+"\n")
            with self.assertRaisesRegex(ValueError, "journal chain"):
                self.fixture(root)

    def test_sensitivity_never_increases_review_cap(self):
        with tempfile.TemporaryDirectory() as root, self.fixture(root) as j:
            run = "anthropic-interpreter-cap-2400"
            b2 = (run, self.sid, "B2")
            b5 = (run, self.sid, "B5")
            self.assertEqual(j.current_wire(b2)["max_tokens"], 2400)
            runner.execute_cell(j, b2, lambda m, _: reply(m, {"decision": "execute", "candidate": CANDIDATE, "confidence": 0.8}))
            self.assertEqual(j.current_wire(b5)["max_tokens"], 1200)
            with self.assertRaisesRegex(ValueError, "outside frozen matrix"):
                j.cell((run, self.sid, "B4"))

    def test_exhausted_transport_does_not_issue_fifth_request(self):
        key = ("openai-repeat-1", self.sid, "B4")
        with tempfile.TemporaryDirectory() as root:
            for _ in range(4):
                with self.fixture(root) as j:
                    with self.assertRaises(runner.Interrupted):
                        runner.execute_cell(j, key, lambda *_: (_ for _ in ()).throw(OSError()))
            with self.fixture(root) as j:
                runner.execute_cell(j, key, lambda *_: self.fail("exhausted cell reissued"))
                self.assertEqual(j.cell(key).terminal, "transport_exhausted")
                self.assertEqual(j.cell(key).missing, 4)

    def test_evidence_root_lock(self):
        with tempfile.TemporaryDirectory() as root, self.fixture(root):
            with self.assertRaises(BlockingIOError):
                self.fixture(root)

    def test_high_cap_charge_settles_2400_but_not_2401(self):
        _, wires, _, _ = self.sources["anthropic"]
        wire = plan.interpreter_wire("anthropic", wires["B2"][self.sid], sensitivity=True)
        bound = runner.reserve("anthropic", wire)
        raw = plan.compact({"usage": {"input_tokens": 100, "output_tokens": 2400}})
        self.assertLessEqual(runner.settle("anthropic", raw, bound, 2400), bound)
        with self.assertRaisesRegex(ValueError, "invalid usage"):
            runner.settle("anthropic", raw, bound, 1200)

    def test_default_cli_is_offline(self):
        from unittest.mock import patch
        with patch.object(runner, "http_transport", side_effect=AssertionError("network called")):
            runner.main(["--run","openai-repeat-1"])

if __name__ == "__main__":
    unittest.main()
