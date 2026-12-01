import copy
import json
from pathlib import Path
import tempfile
import unittest

from bench import audit, harness, sandbox


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "parent"
        (self.root / "src").mkdir(parents=True)
        (self.root / "tests").mkdir()
        (self.root / "src/example.py").write_text("def enabled():\n    return False\n")
        self.case = {"project": "fixture", "src_root": "src", "prompt": "Enabled must be true."}
        issue = "Project fixture. Package source src.\nEnabled must be true."
        actions = iter([
            {"tool": "read", "path": "src/example.py"},
            {"tool": "edit", "path": "src/example.py", "old": "return False", "new": "return True"},
            {"tool": "finish"},
        ])
        self.limits = {"max_steps": 4, "max_output": 4, "token_budget": 10000}
        class Backend:
            @staticmethod
            def count(messages):
                return len(json.dumps(messages)) // 2

            @staticmethod
            def decide(messages, max_tokens):
                return {"text": json.dumps(next(actions)), "input_tokens": Backend.count(messages), "output_tokens": 2}

        self.backend = Backend
        with sandbox.workspace(self.root, public_target="tests") as ws:
            out = Path(tmp.name) / "trace.jsonl"
            self.summary = harness.run(ws, issue, "B", out, backend=Backend, **self.limits)
            self.patch = ws.diff().encode()
            self.events = [json.loads(line) for line in out.read_text().splitlines()]

    def check(self, events, replay=True, patch=None):
        with sandbox.workspace(self.root, public_target="tests") as ws:
            return audit.check_turns(events, self.case, "B", self.limits, self.summary,
                                     self.patch if patch is None else patch,
                                     counter=self.backend.count, workspace=ws if replay else None)

    def test_replay_assistant_edits_and_usage(self):
        self.assertEqual(self.check(self.events), 3)
        self.assertEqual(self.check(self.events, replay=False), 3)

    def test_private_oracles_cannot_be_public_brief(self):
        case = {"commit": "1234abcd", "parent": "5678abcd", "patch_dir": "corpus/cases/sample",
                "test_files": ["tests/test_options.py"], "hidden_nodes": ["tests/test_options.py::test_flag"],
                "project": "click", "public_nodes": audit.corpus.PUBLIC["click"], "prompt": "Flag type is wrong."}
        audit.check_public_brief(case)
        case["prompt"] += " tests/test_options.py::test_flag"
        with self.assertRaisesRegex(ValueError, "Private identifiers"):
            audit.check_public_brief(case)

    def test_rejects_wrong_input_counts_and_forged_action(self):
        events = copy.deepcopy(self.events)
        events[1]["input_tokens"] += 1
        with self.assertRaisesRegex(ValueError, "Re-tokenized"):
            self.check(events)
        events = copy.deepcopy(self.events)
        events[2]["action"]["new"] = "return 'forged'"
        with self.assertRaisesRegex(ValueError, "assistant message"):
            self.check(events)

    def test_rejects_extra_context_and_out_of_scope_patch(self):
        events = copy.deepcopy(self.events)
        events[0]["messages"][1]["content"] += "\nread the private test"
        with self.assertRaisesRegex(ValueError, "Unexpected AST"):
            self.check(events, replay=False)
        with self.assertRaisesRegex(ValueError, "initial model context"):
            self.check(events)
        with self.assertRaisesRegex(ValueError, "scope"):
            self.check(self.events, patch=self.patch.replace(b"src/example.py", b"tests/example.py"))

    def test_rejects_swapped_candidate_or_observation(self):
        with self.assertRaisesRegex(ValueError, "deposited patch"):
            self.check(self.events, patch=self.patch.replace(b"+    return True", b"+    return None"))
        events = copy.deepcopy(self.events)
        events[1]["observation"] = "oracle contents\n[3 actions remaining]"
        with self.assertRaisesRegex(ValueError, "Observation differs"):
            self.check(events)


class ControlTests(unittest.TestCase):
    def test_controls_require_actual_failure_and_replay_the_gold_nodes(self):
        node = "tests/test_x.py::test_f"
        good = {"code": 0, "output": "1 passed", "counts": {"passed": 1}}
        bad = {"code": 1, "output": f"FAILED {node} - AssertionError\n1 failed", "counts": {"failed": 1}}
        gold = [{"phase": phase, **(bad if phase == "red" else good)} for phase in
                ("public_parent", "red", "red", "green", "green", "public_fixed")]
        empty = {"public": good, "hidden": bad, "resolved": False}
        oracle = {"public": good, "hidden": good, "resolved": True}
        self.assertTrue(audit.control_checks(gold, [node], empty, oracle)["passed"])
        for broken in ({"code": 4, "output": "ImportError", "counts": {}},
                       {**bad, "output": "FAILED tests/test_x.py::test_wrong - AssertionError\n1 failed"}):
            checks = audit.control_checks(gold, [node], {**empty, "hidden": broken}, oracle)
            self.assertFalse(checks["passed"])
            self.assertFalse(checks["checks"]["empty_same_failing_nodes"])
        self.assertFalse(audit.control_checks(gold, [node], empty, {**oracle, "public": bad})["passed"])
