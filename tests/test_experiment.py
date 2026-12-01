import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bench import experiment


class ExperimentTest(unittest.TestCase):
    def test_failure_preserves_partial_trace_and_resume_runs_only_missing_pair(self):
        cases = [{"id": "a"}, {"id": "b"}]
        visited = []

        def attempt(case, group, stage):
            visited.append((group, case["id"]))
            (stage / "trajectory.jsonl").write_text("partial evidence")
            if len(visited) == 1:
                raise ValueError("fixture failure during one question")
            return {"summary": {"turns": 2, "status": "submitted"},
                    "judge": {"resolved": False}, "elapsed_seconds": 0.01}

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            with patch.object(experiment, "protocol", return_value={"run": 1}), \
                 patch.object(experiment, "perform", side_effect=attempt), \
                 patch.object(experiment.model, "decide"), \
                 contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(experiment.run(cases, out), 1)
                self.assertEqual(len(visited), 6)
                errors = list((out / ".attempts").glob("*/error.json"))
                self.assertEqual(len(errors), 1)
                self.assertIn("fixture failure", json.loads(errors[0].read_text())["error"])
                self.assertTrue((errors[0].parent / "trajectory.jsonl").exists())
                self.assertFalse((out / "A/a").exists())
                self.assertEqual(experiment.run(cases, out), 0)
                self.assertEqual(visited[-1], ("A", "a"))
                self.assertEqual(len(visited), 7)
                self.assertEqual(experiment.run(cases, out), 0)
                self.assertEqual(len(visited), 7)
            with patch.object(experiment, "protocol", return_value={"run": 2}):
                with self.assertRaisesRegex(ValueError, "Inputs have changed"):
                    experiment.run(cases, out)
