import json

import pytest

from bench.analysis_round2 import paired, summarize, trial


def make_trial(tmp_path):
    events = [{"event": "init"}]
    for step, (meta, ok) in enumerate([({"source_edited": True}, False),
                                       ({"source_edited": False}, False),
                                       ({}, True)], 1):
        events.append({"event": "turn", "step": step, "meta": meta, "ok": ok,
                       "observation": "Tool response", "action": {"tool": "edit", "path": "src/pkg/module.py", "start_line": 10}})
    events.append({"event": "end"})
    sample = {"case": "pkg-01", "judge": {"resolved": False,
              "public": {"code": 0, "counts": {"passed": 2}}, "hidden": {"code": 1, "counts": {"failed": 1}}},
              "elapsed_seconds": 4, "summary": {"turns": 3, "tokens": 100, "input_tokens": 91,
              "output_tokens": 9, "seconds": 2, "changed_paths": ["src/pkg/module.py"], "status": "step_limit", "reflection_count": 0}}
    (tmp_path / "result.json").write_text(json.dumps(sample))
    (tmp_path / "submission.patch").write_text("nonempty")
    (tmp_path / "trajectory.jsonl").write_text("".join(json.dumps(t) + "\n" for t in events))
    return trial(tmp_path, {"id": "pkg-01", "src_root": "src/pkg", "project": "click"})


def test_applied_edit_survives_a_failed_gate_and_v1_falls_back_to_ok(tmp_path):
    row = make_trial(tmp_path)
    assert (row["edit_attempts"], row["edit_applied"], row["ranged_applied"]) == (3, 2, 2)
    assert row["valid"] and not row["resolved"]
    counts = summarize([row])
    assert counts["edit_success_pct"] == pytest.approx(100 * 2 / 3)
    assert summarize([{**row, "edit_attempts": 0, "edit_applied": 0}])["edit_success_pct"] is None


def test_paired_gains_do_not_cancel_the_identification_of_losses(tmp_path):
    row = make_trial(tmp_path)
    other = {**row, "case": "pkg-02", "resolved": True}
    left = [row, other]
    right = [{**other, "resolved": False}, {**row, "resolved": True}]
    effect = paired(left, right)["resolved"]
    assert effect == {"gains": ["pkg-01"], "losses": ["pkg-02"], "delta_pp": 0, "exact_p": 1}
    with pytest.raises(ValueError):
        paired(left, [row, row])
