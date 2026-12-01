from pathlib import Path
import tempfile
import unittest

from bench.analysis import aggregate, attribute, changed_lines, markdown, read_trace


ORACLE = """diff --git a/src/p/calc.py b/src/p/calc.py
--- a/src/p/calc.py
+++ b/src/p/calc.py
@@ -4,3 +4,3 @@
 def f(x):
-    return x
+    return x+1
 # end
"""
CASE = {"id": "demo", "project": "p", "src_root": "src/p"}


def turn(step, tool, ok, observation="", meta=None, **args):
    return {"event": "turn", "step": step, "action": dict(tool=tool, **args),
            "ok": ok, "observation": observation, "meta": meta or {}}


def evaluate(turns, patch="", public=True, hidden=False, judge_update=None):
    init = {"event": "init", "messages": [{"content": "prompt"}]}
    verdict = lambda ok: {"code": int(not ok), "counts": {"passed" if ok else "failed": 1}}
    result = {"summary": dict(status="step_limit", turns=len(turns), seconds=4,
                              input_tokens=10, output_tokens=1, tokens=11), "group": "A", "elapsed_seconds": 5,
              "judge": {"resolved": public and hidden, "public": verdict(public), "hidden": verdict(hidden)}}
    result["judge"].update(judge_update or {})
    return attribute(CASE, result, [init, *turns], ORACLE, patch)


class AnalysisTest(unittest.TestCase):
    def test_json_lines_preserves_unicode_line_separators_in_model_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trajectory.jsonl"
            path.write_text('{"assistant":"a\u0085b\u2028c"}\n{"event":"finish"}\n')
            self.assertEqual(read_trace(path), [{"assistant": "a\u0085b\u2028c"}, {"event": "finish"}])

    def test_overlap_uses_edited_parent_lines_or_insertion_anchor(self):
        self.assertEqual(changed_lines(ORACLE), {"src/p/calc.py": {5}})
        after_six = ORACLE.split("@@")[0] + "@@ -6,0 +7 @@\n+new\n"
        self.assertEqual(changed_lines(after_six), {"src/p/calc.py": {6}})

    def test_reading_key_line_requires_actual_pre_edit_observation(self):
        trace = [turn(1, "read", True, "4|def f(x):\n[output truncated]", path="src/p/calc.py",
                      meta={"read_range": [4, 10]}), turn(2, "edit", True, path="src/p/calc.py"),
                 turn(3, "read", True, "5|return 0", path="src/p/calc.py")]
        row = evaluate(trace, ORACLE)
        self.assertEqual(row["visible_gold_lines"], [])
        self.assertEqual(row["overlapping_parent_lines"], {"src/p/calc.py": [5]})
        self.assertEqual(row["label"], "overlapping_site_failure")

    def test_site_location_and_alternative_fix(self):
        trace = [turn(1, "read", True, "5|    return x", path="src/p/calc.py")]
        self.assertEqual(evaluate(trace)["label"], "no_source_change")
        self.assertEqual(evaluate(trace)["visible_gold_lines"][0]["parent_lines"], [5])
        self.assertEqual(evaluate(trace, ORACLE.replace("-4,3", "-10,3"))["label"], "other_site_patch")
        elsewhere = ORACLE.replace("calc.py", "other.py")
        self.assertEqual(evaluate(trace, elsewhere)["label"], "other_file_patch")
        self.assertEqual(evaluate(trace, elsewhere, hidden=True)["label"], "resolved")

    def test_selftest_only_counts_if_final_source_passed_and_smoke_precedes(self):
        trace = [turn(1, "edit", True, path="src/p/calc.py"),
                 turn(2, "write", True, path="tests/test_agent_one.py"),
                 turn(3, "test", True, "1 passed in 0.00s", target="tests/test_agent_one.py::test_x")]
        self.assertEqual(evaluate(trace, ORACLE)["label"], "selftest_gap")
        self.assertEqual(evaluate(trace, ORACLE, public=False)["label"], "public_regression")
        trace += [turn(4, "edit", True, path="src/p/calc.py")]
        self.assertEqual(evaluate(trace, ORACLE)["label"], "overlapping_site_failure")

    def test_rejections_and_repeated_trace_evidence(self):
        trace = [turn(i, "edit", False, f"Ambiguous edit\n[{10-i} actions remaining]", path="src/p/calc.py") for i in (1, 2)]
        row = evaluate(trace)
        self.assertEqual(row["label"], "edit_rejected")
        self.assertEqual(row["rejected_source_edit_steps"], [1, 2])
        self.assertEqual(row["same_error_pairs"], [[1, 2]])
        trace = [turn(i, "search", True, "(no matches)", query="zzz") for i in (1, 2)]
        self.assertEqual(evaluate(trace)["label"], "repeated_lookup")
        trace = [turn(1, "read", False, "Missing", path="a"), turn(2, "test", False, "Error", target="x")]
        self.assertEqual(evaluate(trace)["consecutive_error_pairs"], [[1, 2]])
        self.assertEqual(evaluate(trace)["same_error_pairs"], [])

    def test_repeated_bad_commands_and_malformed_json_are_distinguishable(self):
        trace = [turn(i, "test", False, "Missing or out-of-scope test target") for i in (1, 2)]
        self.assertEqual(evaluate(trace)["label"], "test_target_loop")
        trace = [turn(i, "", False, "Tool error (JSONDecodeError)") for i in (1, 2)]
        self.assertEqual(evaluate(trace)["label"], "protocol_loop")

    def test_candidate_import_failure_requires_a_traceback_frame_in_changed_file(self):
        trace = [turn(1, "edit", True, path="src/p/calc.py")]
        failure = {"code": 4, "counts": {},
                   "output": 'ImportError while loading conftest\nE File "src/p/calc.py", line 5\nE   SyntaxError: invalid syntax\n'}
        verdict = {"public": failure, "hidden": failure}
        row = evaluate(trace, ORACLE, judge_update=verdict)
        self.assertEqual(row["label"], "candidate_import_failure")
        self.assertEqual(row["candidate_collection_errors"]["public"]["line"], 5)
        self.assertEqual(evaluate(trace, ORACLE.replace("calc.py", "other.py"), judge_update=verdict)["label"],
                         "judge_inconclusive")

    def test_late_interpreter_warning_preserves_observed_pytest_failure(self):
        failed = {"code": 1, "counts": {}, "output": "FAILED tests/test_f.py::test_value - assert 0 == 1\n1 failed in 0.1s\nsys:1: RuntimeWarning: coroutine never awaited"}
        row = evaluate([turn(1, "edit", True, path="src/p/calc.py")], ORACLE, judge_update={"public": failed})
        self.assertEqual(row["label"], "public_regression")

    def test_definition_time_failure_uses_innermost_frame(self):
        trace = [turn(1, "edit", True, path="src/p/calc.py")]
        output = "src/p/calc.py:2: in <module>\nsrc/p/calc.py:7: in Term\nE   NameError: name 'Term' is not defined"
        failure = {"code": 4, "counts": {}, "output": output}
        result = evaluate(trace, ORACLE, judge_update={"public": failure, "hidden": failure})
        self.assertEqual(result["candidate_collection_errors"]["public"]["line"], 7)
        failure["output"] = output.replace("calc.py:7", "other.py:7")
        result = evaluate(trace, ORACLE, judge_update={"public": failure, "hidden": failure})
        self.assertEqual(result["label"], "judge_inconclusive")

    def test_paired_distinguishes_globally_flat_but_different_successes(self):
        trials = []
        for g in "ABC":
            for index in range(2):
                row = evaluate([turn(1, "read", True, path="src/p/a.py")], hidden=(g == "A") == bool(index))
                trials.append({**row, "case": str(index), "group": g})
        data = aggregate(trials)
        self.assertEqual(data["groups"]["A"]["resolved_rate_pct"], 50)
        self.assertEqual(data["paired"]["A_B"]["gains"], ["0"])
        self.assertEqual(data["paired"]["A_B"]["losses"], ["1"])
        self.assertIn("同题转移数", markdown(dict(data, error_attempts=0)))
        with self.assertRaises(ValueError):
            aggregate(trials[:-1])
