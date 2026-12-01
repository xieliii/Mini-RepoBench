import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bench import round2


class Round2ProtocolTest(unittest.TestCase):
    def test_every_increment_has_the_same_budget_and_one_backend(self):
        configs = round2.ARMS
        self.assertEqual(len(configs), 8)
        self.assertTrue(all(c["limits"] == round2.LIMITS for c in configs.values()))
        self.assertEqual({c["model"] for n, c in configs.items() if n.startswith("coder")}, {"coder"})
        self.assertEqual(round2.verify_reference(), "cae398a73b8c44394d26e4c82c2a76770e799533")

    def test_output_never_resolves_into_the_baseline(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(round2, "ROOT", Path(tmp)):
            dest = Path(tmp) / "results"
            for name in ("reference", "round2"):
                (dest / name).mkdir(parents=True)
            (dest / "round2" / "alias").symlink_to(dest / "reference", target_is_directory=True)
            for forbidden in [dest, dest / "reference" / "new", dest / "round2/../reference", dest/"round2/alias"]:
                with self.assertRaises(ValueError):
                    round2.output_dir(forbidden)
            self.assertEqual(round2.output_dir(dest/"round2"), (dest/"round2").resolve())
