import pytest

from bench.analysis_round3 import compare, witness, outcome


def test_uncertified_and_incompatible_tests_do_not_get_semantic_credit():
    recording = dict(green=False, red=False, first_write_step=1, red_step=None,
                     first_edit_step=None, first_green_step=None)
    audit = dict(locked=False, stable_parent_red=False, stable_candidate_green=False,
                 stable_oracle_green=False, v2_patch_outcome="unmeasured")
    missed = witness(recording, audit)
    assert missed["authored"] and not missed["red_to_green"]
    assert missed["upstream_compatible"] is None
    locked = witness({**recording, "red": True, "red_step": 1, "first_edit_step": 2,
                      "first_green_step": 2, "green": True},
                     {**audit, "locked": True, "stable_parent_red": True, "stable_candidate_green": True, "v2_patch_outcome":"stable_behavior_failure"})
    assert locked["red_to_green"] and not locked["upstream_compatible"]
    assert outcome({"resolved": False, "valid": True, "hidden": False, "nonempty": True}) == "public_only"
    with pytest.raises(ValueError):
        witness({**recording, "red": True}, audit)


def test_paired_subgroup_never_counts_lost_patches_as_rescues():
    def row(case, valid=False, resolved=False):
        return dict(case=case, resolved=resolved, public=valid, hidden=resolved, valid=valid,
                    nonempty=valid, authored=False, public_only=valid and not resolved,
                    v2_patch_outcome="unmeasured", turns=5, input_tokens=20, output_tokens=4, tokens=24, seconds=1.5)
    before = [row("a", True), row("b", True), row("c")]
    after = [row("b"), row("c", True), row("a", True, True)]
    effect = compare(before, after)
    assert effect["metrics"]["valid"] == {"gains": ["c"], "losses": ["b"], "delta_pp": 0}
    assert effect["baseline_public_only"]["resolved"] == ["a"]
    assert effect["baseline_public_only"]["empty"] == ["b"]
    assert effect["metrics"]["resolved"]["gains"] == ["a"]
    with pytest.raises(ValueError):
        compare(before, after[:1] * 3)


def test_final_cutoff_with_frozen_green_can_still_fail_external_judge(tmp_path):
    import json
    from bench import analysis_round3 as a
    from bench.experiment import digest

    case = tmp_path / "pkg-01"
    case.mkdir()
    turns = [{"event": "init"}, {"event": "turn", "action": {"tool": "read"}},
             {"event": "turn", "action": {"tool": "finish"}}, {"event": "finish"}]
    (case / "trajectory.jsonl").write_text("".join(json.dumps(t) + "\n" for t in turns))
    (case / "submission.patch").write_bytes(b"candidate diff")
    result = {"case": case.name, "arm": a.TREATMENT, "submission_sha256": digest(b"candidate diff"),
              "judge": {"resolved": False, "public": {"code": 0, "counts": {"passed": 4}},
                        "hidden": {"code": 1, "counts": {"failed": 1}}},
              "summary": {"turns": 2, "input_tokens": 8, "output_tokens": 4, "tokens": 12,
                          "seconds": 2, "status": "token_limit"},
              "behavior": {"red": True, "green": True, "first_write_step": 1, "red_step": 1,
                           "first_edit_step": 2, "first_green_step": 2}}
    (case / "result.json").write_text(json.dumps(result))
    audit = {"case": case.name, "passed": True, "result_sha256": digest((case / "result.json").read_bytes()),
             "own_test": {"locked": True, "stable_parent_red": True, "stable_candidate_green": True,
                          "stable_oracle_green": True, "v2_patch_outcome": "stable_green"}}
    row = a.trial(case, a.TREATMENT, audit)
    assert row["red_to_green"] and row["green_hidden_gap"] and row["upstream_compatible"]
    assert not row["resolved"] and row["outcome"] == "public_only" and row["stop"] == "token_limit"
    assert a.summarize([row])["green_hidden_gap_upstream_compatible"] == [case.name]
    with pytest.raises(ValueError, match="since audit"):
        a.trial(case, a.TREATMENT, {**audit, "result_sha256": "stale"})
