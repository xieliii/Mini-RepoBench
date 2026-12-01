import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.models_v2 import Backend, get_backend


class ModelLockTest(unittest.TestCase):
    def test_both_model_indices_and_all_shards_are_pinned(self):
        for alias, expected in (("general", 1), ("coder", 2)):
            lock = get_backend(alias).metadata
            self.assertEqual(len(lock["revision"]), 40)
            self.assertIn("tokenizer_config.json", lock["files"])
            self.assertIn("model.safetensors.index.json", lock["files"])
            self.assertEqual(sum(p.endswith(".safetensors") for p in lock["files"]), expected)
            for name, spec in lock["files"].items():
                self.assertEqual(len(spec["sha256"]), 64, name)

    def test_verify_rejects_same_size_corruption_and_extra_shard(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            shard = path / "model.safetensors"
            shard.write_bytes(b"ok")
            spec = {"bytes": 2, "sha256": hashlib.sha256(b"ok").hexdigest()}
            backend = Backend({"files": {shard.name: spec}})
            with patch.object(backend, "_snapshot", return_value=path):
                self.assertEqual(backend.verify(), path)
                (path / "unexpected.safetensors").write_bytes(b"")
                with self.assertRaisesRegex(ValueError, "unexpected model shard"):
                    backend.verify()
                shard.write_bytes(b"no")
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    backend.verify()
