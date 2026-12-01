"""No model or upstream checkout is required for the protocol tests."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.harness import RepoMap, condensed, run
from bench.sandbox import Workspace


class Script:
    def __init__(self, actions):
        self.actions = iter(actions)
        self.prompts = []

    def count(self, messages):
        return 4

    def decide(self, messages, max_tokens):
        self.prompts.append([message.copy() for message in messages])
        return {"text": json.dumps(next(self.actions)), "input_tokens": 4, "output_tokens": 2}


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name) / "checkout"
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir()
        self.path = "src/sample.py"
        (root / self.path).write_text("class Sample:\n    def enabled(self):\n        return False\n")
        self.ws = Workspace(root, public_target="tests")
        self.trace = Path(self.temp.name) / "trajectory.jsonl"
        self.read = {"tool": "read", "path": self.path}
        self.edit = {"tool": "edit", "path": self.path, "old": "return False", "new": "return True"}
        self.finish = {"tool": "finish"}

    def play(self, group, actions, **limits):
        backend = Script(actions)
        summary = run(self.ws, "Enabled should be true.", group, self.trace, backend=backend, **limits)
        records = [json.loads(line) for line in self.trace.read_text().splitlines()]
        self.assertEqual(records[-1]["status"], summary["status"])
        turns = [r for r in records if r["event"] == "turn"]
        messages = records[0]["messages"]
        for turn, actual in zip(turns, backend.prompts):
            self.assertEqual(messages, actual)
            messages += [{"role": "assistant", "content": turn["assistant"]},
                         {"role": "user", "content": turn["observation"]}]
        return summary, turns

    def test_baseline_inspection_then_edits_without_gate(self):
        with patch.object(self.ws, "pytest", side_effect=AssertionError("unexpected gate")):
            summary, turns = self.play("A", [self.finish, self.read, self.edit, self.finish])
        self.assertFalse(turns[0]["ok"])
        self.assertIn("2|    def enabled", turns[1]["observation"])
        self.assertEqual(turns[2]["meta"]["changed_paths"], [self.path])
        self.assertEqual((summary["status"], summary["turns"], summary["tokens"]), ("submitted", 4, 24))

    def test_same_token_and_step_limits(self):
        summary, turns = self.play("A", [self.read], token_budget=7, max_output=5)
        self.assertEqual(summary["status"], "token_limit")
        self.assertEqual(turns[0]["meta"]["output_cap"], 3)
        self.trace.unlink()
        summary, turns = self.play("B", [self.read, self.edit], max_steps=2)
        self.assertEqual(summary["status"], "step_limit")
        self.assertEqual(len(turns), 2)
        self.assertIn("0 actions remaining", turns[-1]["observation"])

    def test_map_and_structured_truncation(self):
        index = RepoMap(self.ws)
        self.assertIn("src/sample.py:2-3 Sample.enabled", index.search("enabled"))
        hits = "src/a.py:1:foo\n" * 100 + "src/b.py:1:foo\n"
        self.assertIn("src/b.py", condensed(hits, "search", 200))
        stack = "noise\n" * 100 + "tests/test_x.py:44: in test_enabled\nE   AssertionError\n1 failed\n"
        output = condensed(stack, "test", 180)
        self.assertIn("tests/test_x.py:44", output)
        self.assertIn("1 failed", output)

    def test_consecutive_noops_reflect_only_in_c(self):
        no_op = {**self.edit, "new": "return False"}
        wrong_fragment = {**self.edit, "old": "missing"}
        for group in ("B", "C"):
            summary, turns = self.play(group, [self.read, no_op, wrong_fragment], max_steps=3)
            self.assertEqual(summary["reflection_count"], int(group == "C"))
            self.assertEqual(turns[-1]["meta"]["reflection"], group == "C")
            self.trace.unlink()

    def test_gate_rejects_skips_and_requires_review_of_current_diff(self):
        skipped = dict(code=0, output="1 skipped", counts={"skipped": 1}, seconds=0.1)
        green = dict(code=0, output="1 passed", counts={"passed": 1}, seconds=0.1)
        other = {**self.edit, "old": "return True", "new": "return bool(1)"}
        with patch.object(self.ws, "pytest", side_effect=[skipped, green, green]) as smoke:
            summary, turns = self.play("C", [self.read, self.edit, self.finish, self.finish,
                                             other, self.finish, self.finish])
        self.assertEqual((summary["status"], summary["gate_checks"], smoke.call_count), ("submitted", 3, 3))
        self.assertFalse(turns[2]["meta"]["gate"]["passed"])
        self.assertIn("+        return True", turns[3]["meta"]["gate"]["diff"])
        self.assertIn("+        return bool(1)", turns[5]["meta"]["gate"]["diff"])
        self.assertTrue(turns[5]["meta"]["gate"]["passed"])


if __name__ == "__main__":
    unittest.main()
