import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from bench import sandbox


RUNTIME = Path(__file__).resolve().parents[1] / ".cache" / "venv" / "bin" / "python"
HIDDEN_PATCH = b"""diff --git a/tests/test_hidden.py b/tests/test_hidden.py
new file mode 100644
--- /dev/null
+++ b/tests/test_hidden.py
@@ -0,0 +1,3 @@
+from widget import increment
+def test_boundary():
+    assert increment(0) == 1
"""


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.snapshot = Path(self.temp.name).resolve() / "repo"
        (self.snapshot / "src").mkdir(parents=True)
        (self.snapshot / "tests").mkdir()
        self.source = self.snapshot / "src/widget.py"
        self.source.write_text("def increment(n):\n    return n + 1 if n else 0\n")
        self.smoke = "tests/test_public.py"
        (self.snapshot / self.smoke).write_text(
            "from widget import increment\ndef test_smoke():\n    assert increment(1) == 2\n")
        self.runtime = RUNTIME if RUNTIME.exists() else Path(sys.executable)
        self.options = dict(source_dirs=("src",), python=self.runtime, public_target=self.smoke)

    def test_projected_tools_and_minimal_source_diff(self):
        with sandbox.workspace(self.snapshot, **self.options) as ws:
            self.assertIn("src/widget.py:1:", ws.search("increment"))
            for name in (".git/config", "../outside", self.smoke, "/absolute.py"):
                with self.assertRaises(ValueError):
                    ws.write(name, "print(1)")
            ws.write("tests/test_agent_try.py", "def test_mine(): pass\n")
            ws.edit("src/widget.py", " if n else 0", "")
            self.assertEqual(list(ws.changes()), ["src/widget.py"])
            self.assertIn("+    return n + 1\n", ws.diff())
            self.assertNotIn("test_agent_try", ws.diff())
            ws.write("src/widget.py", self.source.read_text())
            self.assertEqual(ws.diff(), "")
            with self.assertRaises(ValueError):
                ws.pytest("-k")
        self.assertIn("if n else 0", self.source.read_text())

    def test_snapshot_rejects_links_and_history(self):
        (self.snapshot / "ref").symlink_to(self.source)
        with self.assertRaises(ValueError):
            sandbox.Workspace(self.snapshot, **self.options)
        (self.snapshot / "ref").unlink()
        (self.snapshot / ".git").mkdir()
        with self.assertRaises(ValueError):
            sandbox.Workspace(self.snapshot, **self.options)

    def test_process_can_only_read_snapshot_and_write_its_scratch(self):
        fixture = self.snapshot.parent / "private_fixture.txt"
        fixture.write_text("unit test marker")
        src = f"""
import os, socket
from pathlib import Path
import pytest

def test_visibility(tmp_path):
    assert 'MRB_PRIVATE_TEST_MARKER' not in os.environ
    with pytest.raises(OSError):
        Path({str(fixture)!r}).read_bytes()
    with pytest.raises(OSError):
        Path(__file__).write_text('changed')
    with pytest.raises(OSError):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
    (tmp_path / 'writable').write_text('scratch')
"""
        (self.snapshot / self.smoke).write_text(src)
        with patch.dict(os.environ, {"MRB_PRIVATE_TEST_MARKER": "unit-test"}):
            result = sandbox.test(self.snapshot, self.runtime, self.smoke)
        self.assertTrue(sandbox.green(result), result["output"])
        self.assertEqual((self.snapshot / self.smoke).read_text(), src)

    def test_private_grading_uses_two_fresh_trees(self):
        grade = dict(snapshot=self.snapshot, test_patch=HIDDEN_PATCH,
                     hidden_target="tests/test_hidden.py", **self.options)
        wrong = sandbox.judge(changes={}, **grade)
        self.assertEqual(wrong["public"]["counts"], {"passed": 1})
        self.assertEqual(wrong["hidden"]["counts"], {"failed": 1})
        self.assertFalse(wrong["resolved"])
        correct = sandbox.judge(changes={"src/widget.py": "def increment(n): return n + 1\n"}, **grade)
        self.assertTrue(correct["resolved"], correct)
        broken = sandbox.judge(changes={"src/widget.py": "def increment(n): return 1\n"}, **grade)
        self.assertTrue(sandbox.green(broken["hidden"]))
        self.assertFalse(broken["resolved"])
        with self.assertRaises(ValueError):
            sandbox.judge(changes={self.smoke: "wrong"}, **grade)
        self.assertFalse((self.snapshot / "tests/test_hidden.py").exists())

    def test_skip_empty_and_unavailable_sandbox_fail_closed(self):
        for counts in ({}, {"skipped": 1}, {"xfailed": 1}, {"skipped": 1, "passed": 1}):
            self.assertFalse(sandbox.green(dict(code=0, counts=counts)))
        with patch.object(sandbox.sys, "platform", "unsupported"):
            with self.assertRaises(RuntimeError):
                sandbox.test(self.snapshot, self.runtime, self.smoke)
