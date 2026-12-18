from pathlib import Path
from unittest.mock import patch

import pytest

from bench import round3


def test_previous_archives_match_the_original_git_objects():
    evidence = round3.verify_archives()
    assert evidence["reference"]["files"] == 230
    assert evidence["round2"]["files"] == 608
    assert evidence["round2"]["tree"] == "efce81a61f9807ec93868802a0f6ac937bc2012f"


def test_round3_outputs_cannot_follow_links_into_old_results(tmp_path):
    with patch.object(round3, "ROOT", tmp_path):
        new, old = (tmp_path/"results"/name for name in ("round3", "round2"))
        new.mkdir(parents=True)
        old.mkdir()
        (new/"redirect").symlink_to(old, target_is_directory=True)
        assert round3.output_dir(new/"trial") == new/"trial"
        for location in (old, tmp_path/"results/reference", new/"redirect/subdir"):
            with pytest.raises(ValueError):
                round3.output_dir(location)


def test_resume_rejects_unpublished_or_corrupt_evidence(tmp_path):
    assert not round3.finished(tmp_path/"case")
    trial = tmp_path/"case"
    trial.mkdir()
    with pytest.raises(ValueError):
        round3.finished(trial)
    import json
    payload = {}
    for filename, key in round3.ARTIFACTS.items():
        (trial/filename).write_bytes(b"evidence")
        payload[key] = round3.experiment.digest(b"evidence")
    (trial/"result.json").write_text(json.dumps(payload))
    assert round3.finished(trial)
    (trial/"authored_regression.py").write_bytes(b"changed")
    with pytest.raises(ValueError):
        round3.finished(trial)
