import copy
import json
from pathlib import Path
import tempfile
import unittest

from bench import audit_round2 as review
from bench import corpus, harness, harness_v2, sandbox


class Round2AuditTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="round2-audit-test-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.parent = self.tmp / "parent"
        (self.parent / "src").mkdir(parents=True)
        (self.parent / "tests").mkdir()
        (self.parent / "src/demo.py").write_text("def run():\n    return 1\n")
        (self.parent / "tests/test_smoke.py").write_text("from demo import run\ndef test_int(): assert isinstance(run(), int)\n")
        self.case = {"project": "demo", "src_root": "src", "prompt": "run() should return 2."}
        self.opts = dict(source_dirs=["src"], public_target=["tests/test_smoke.py"], python=corpus.python())
        self.limits = {"max_steps": 6, "max_output": 128, "token_budget": 32000}

    @staticmethod
    def count(messages):
        return len(json.dumps(messages, ensure_ascii=False))

    def trial(self, version, group, features=None):
        events = iter([{"tool": "read", "path": "src/demo.py"},
                       {"tool": "edit", "path": "src/demo.py", "old": "return 1", "new": "return 2"},
                       {"tool": "finish"}])
        count = self.count
        class Backend:
            @staticmethod
            def decide(messages, max_tokens):
                return {"text": json.dumps(next(events)), "input_tokens": count(messages), "output_tokens": 3}
        Backend.count = staticmethod(count)
        path = self.tmp / (version + group + ".jsonl")
        config = {"harness": version, "group": group, "features": features, "limits": self.limits}
        with sandbox.workspace(self.parent, **self.opts) as ws:
            args = (ws, "Project demo. Package source src.\n" + self.case["prompt"], group, path)
            if version == "v2":
                summary = harness_v2.run(*args, features=features, backend=Backend, **self.limits)
            else:
                summary = harness.run(*args, backend=Backend, **self.limits)
            patch = ws.diff().encode()
        return [json.loads(s) for s in path.read_bytes().splitlines()], config, summary, patch

    def verify(self, item):
        events, config, summary, patch = item
        with sandbox.workspace(self.parent, **self.opts) as ws:
            return review.replay(events, self.case, config, summary, patch, ws, self.count)

    def test_v1_v2_map_and_gate_trials_replay(self):
        for version, group, features in (("v1", "B", None), ("v2", "B", "map_only"), ("v2", "C", None)):
            with self.subTest(version=version, group=group):
                item = self.trial(version, group, features)
                self.assertEqual(self.verify(item), 3)
                if version == "v2" and group == "C":
                    self.assertTrue(item[0][2]["meta"]["gate"]["passed"])
                    other = copy.deepcopy(item)
                    other[0][2]["meta"]["gate"]["counts"]["passed"] += 5
                    with self.assertRaisesRegex(ValueError, "metadata"):
                        self.verify(other)

    def test_rejects_wrong_tokenizer_forged_edit_or_context(self):
        item = self.trial("v2", "A")
        for field in ("input_tokens", "action", "observation"):
            forged = copy.deepcopy(item)
            target = forged[0][1]
            if field == "input_tokens":
                target[field] += 1
                target["meta"]["counted_input"] += 1
            elif field == "action":
                target[field]["path"] = "src/another.py"
            else:
                target[field] += " unexpectedly exposed data"
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.verify(forged)
        with self.assertRaisesRegex(ValueError, "deposited patch"):
            self.verify((*item[:3], item[3].replace(b"+    return 2", b"+    return 3")))

    def test_private_destinations_including_links_are_refused(self):
        ref = self.tmp / "results/reference"
        ref.mkdir(parents=True)
        alias = self.tmp / "alias"
        alias.symlink_to(ref, target_is_directory=True)
        for path in (ref, alias / "audit.json", review.ROOT / "bench/new.json"):
            with self.assertRaises(ValueError):
                review.safe_output(path)

    def test_persists_disjoint_arms_and_invalidates_failed_repeat(self):
        data = {"passed": True, "traces_verified": 1, "requests_reconstructed": 3,
                "requests_retokenized": 3, "submissions_rejudged": 1}
        spec = {"arms": {"a": {}, "b": {}}}
        for key in "ab":
            review.publish_arm(self.tmp, spec, "hash", key, data, {})
        summary = json.loads((self.tmp / "audit.json").read_text())
        self.assertTrue(summary["passed"])
        self.assertEqual(summary["requests_retokenized"], 6)
        review.publish_arm(self.tmp, spec, "hash", "b", {**data, "passed": False}, {})
        self.assertFalse(json.loads((self.tmp / "audit.json").read_text())["passed"])
        with self.assertRaisesRegex(ValueError, "another protocol"):
            review.publish_arm(self.tmp, spec, "other", "b", data, {})

    def test_solver_and_trial_clocks_bound_measured_turn_time(self):
        trial = {"summary": {"seconds": 1.1}, "elapsed_seconds": 1.2}
        review.check_clocks([{"event": "turn", "seconds": 1.0}], trial)
        for t in (-1.0, float("nan"), 100.0):
            with self.assertRaises(ValueError):
                review.check_clocks([{"event": "turn", "seconds": t}], trial)

    def test_rejudgment_compares_failing_node_ids_even_with_identical_counts(self):
        public = {"code": 0, "counts": {"passed": 2}, "output": "2 passed in 0.10s"}
        failed = {"code": 1, "counts": {"passed": 1, "failed": 1}, "output": "FAILED tests/test_a.py::test_a"}
        old = {"resolved": False, "public": public, "hidden": failed}
        new = {**old, "hidden": {**failed, "output": "FAILED tests/test_a.py::test_b"}}
        self.assertFalse(review._same_test_evidence(new, old))
