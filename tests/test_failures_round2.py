import unittest

from bench.failures_round2 import classify


def run(code, counts, output=""):
    return dict(code=code, counts=counts, output=output)


def outcome(public=None, hidden=None, paths=()):
    return {"summary": {"changed_paths": list(paths)},
            "judge": {"public": public or run(0, {"passed": 1}), "resolved": False,
                      "hidden": hidden or run(1, {"failed": 1})}}


def turn(tool, *, ok=True, obs="", meta=None, **args):
    return {"action": {"tool": tool, **args}, "ok": ok, "observation": obs, "meta": meta or {}}


class FailureLabelsTest(unittest.TestCase):
    def test_pytest_shutdown_warning_keeps_public_failure(self):
        d = outcome(public=run(1, {}, "FAILED tests/test_api.py::test_x - AssertionError\nRuntimeWarning"))
        self.assertEqual(classify([], d, True), "public_regression")

    def test_collection_distinct_from_missing_tests_and_hidden_residual(self):
        self.assertEqual(classify([], outcome(hidden=run(2, {}, "1 error during collection")), True),
                         "collection_failure")
        self.assertEqual(classify([], outcome(hidden=run(4, {}, "target not found")), True),
                         "judge_inconclusive")
        self.assertEqual(classify([], outcome(), True), "hidden_residual")

    def test_gap_requires_current_source_and_passing_authored_test(self):
        name = "tests/test_agent_smoke.py"
        ts = [turn("write", path=name), turn("test", target=name, meta={"test": {"code": 0}}, obs="1 passed")]
        self.assertEqual(classify(ts, outcome(), True), "selftest_gap")
        # V2 applied a source edit but marked its attached gate as failed.
        self.assertEqual(classify(ts + [turn("edit", path="src/lib.py", ok=False, meta={"source_edited": True})],
                                  outcome(), True), "hidden_residual")
        self.assertEqual(classify(ts + [turn("test", target=name, ok=False, meta={"test": {"code": 1}})],
                                  outcome(), True), "hidden_residual")

    def test_anchor_failure_is_comparable_across_versions(self):
        old = turn("edit", path="src/lib.py", ok=False, obs="Tool error (ValueError): Old text must match exactly once")
        modern = turn("edit", path="src/lib.py", ok=False, meta={"edit_diagnostic": {"type": "ambiguous"}})
        for event in (old, modern):
            self.assertEqual(classify([event], outcome(), False), "anchor_rejected")
        self.assertEqual(classify([turn("edit", meta={"changed_paths": ["src/lib.py"]}), modern],
                                  outcome(), False), "source_reverted")

    def test_empty_sources_and_read_breadth(self):
        self.assertEqual(classify([turn("search"), turn("search"), turn("finish")], outcome(), False),
                         "repeated_lookup")
        self.assertEqual(classify([turn("search"), turn("read", path="docs/index.md")], outcome(), False),
                         "search_without_read")
        errors = [turn("write", ok=False, obs="Tool error"), turn("test", ok=False, obs="Tool error")]
        self.assertEqual(classify(errors, outcome(), False), "invalid_actions")
        reads = [turn("read", path=f"src/{i}.py", meta={"read_range": [1, 1]}, obs="1|# example") for i in range(3)]
        self.assertEqual(classify(reads[:2], outcome(), False), "read_without_patch")
        self.assertEqual(classify(reads, outcome(), False), "multi_file_read")
