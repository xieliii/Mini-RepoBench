import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from bench.corpus import failure_nodes, test_nodes as changed_nodes, unpack


class CorpusTest(unittest.TestCase):
    def test_decorators_and_class_methods(self):
        text = "class TestMap:\n    @param(1)\n    def test_default(self):\n        pass\n\ndef test_other(): pass\n"
        self.assertEqual(changed_nodes(text, "@@ -2 +2 @@"), ["TestMap::test_default"])

    def test_failure_requires_matching_selected_node(self):
        target = ["tests/test_foo.py::test_value"]
        red = {"code": 1, "counts": {"failed": 1}, "output": "FAILED tests/test_foo.py::test_value[1] - ValueError"}
        self.assertEqual(failure_nodes(red, target), [target[0] + "[1]"])
        self.assertFalse(failure_nodes(dict(red, code=124), target))
        self.assertFalse(failure_nodes(dict(red, counts={"error": 1}), target))
        self.assertFalse(failure_nodes(red, ["tests/test_foo.py::test_other"]))

    def test_snapshot_only_regular_relative_files(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name in [".git/config", "src/pkg.py"]:
                item = tarfile.TarInfo(name)
                item.size = 2
                tar.addfile(item, io.BytesIO(b"ok"))
            link = tarfile.TarInfo("src/link")
            link.type = tarfile.SYMTYPE
            link.linkname = "/"
            tar.addfile(link)
        with tempfile.TemporaryDirectory() as tmp:
            buf.seek(0)
            root = unpack(buf, Path(tmp) / "out")
            self.assertEqual([p.relative_to(root).as_posix() for p in root.rglob("*")], ["src", "src/pkg.py"])
            with self.assertRaises(ValueError):
                unpack(buf, root)

    def test_snapshot_rejects_traversal(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            tar.addfile(tarfile.TarInfo("../outside"))
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
            buf.seek(0)
            unpack(buf, Path(tmp) / "out")
