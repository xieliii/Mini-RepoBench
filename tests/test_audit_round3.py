import copy
import json
from pathlib import Path

import pytest

from bench import audit_round3 as review, corpus, sandbox


SOURCE = "src/example/__init__.py"
PROPOSED = b"from example import label\n\ndef test_label():\n    assert label() == 'new'\n"
NODE = review.TEST + "::test_label"


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "parent"
    (root / "src/example").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / SOURCE).write_text("def label():\n    return 'old'\n")
    (root / "tests/test_smoke.py").write_text("from example import label\ndef test_type(): assert isinstance(label(), str)\n")
    opts = dict(source_dirs=["src/example"], public_target=["tests/test_smoke.py"], python=corpus.python())
    return root, opts


def test_private_oracle_measurement_independent_of_candidate_and_node_counts(setup):
    parent, opts = setup
    accepted = {"test_sha256": review.checksum(PROPOSED), "red": True, "green": True,
                "red_total": 1, "red_nodes": [NODE]}
    # The candidate makes this authored test pass, but a different implementation
    # in the upstream control contradicts the model's expected value.
    oracle = (b"diff --git a/src/example/__init__.py b/src/example/__init__.py\n"
              b"--- a/src/example/__init__.py\n+++ b/src/example/__init__.py\n"
              b"@@ -1,2 +1,2 @@\n def label():\n-    return 'old'\n+    return 'maintainer'\n")
    own = review.own_test_evidence(parent, opts, PROPOSED, {SOURCE: "def label(): return 'new'\n"}, accepted, oracle, baseline_patch=b"")
    assert own["stable_parent_red"] and own["stable_candidate_green"] and not own["stable_oracle_green"]
    assert all(len(own[k]) == 2 for k in ("parent", "candidate", "oracle", "baseline_patch"))
    assert own["v2_patch_outcome"] == "stable_behavior_failure" and own["v2_patch_failure_nodes"] == [NODE]
    for r in own["candidate"]:
        assert r["red_nodes_check"]["counts"] == {"passed": 1}
    assert not review.red_matches(own["parent"][0], ["tests/test_other.py::test_other"], 1)


@pytest.mark.parametrize(("baseline_line", "outcome"), [("    return 'new'", "stable_green"),
                                                           ("    return missing_name", "stable_behavior_failure"),
                                                           ("    return (", "inconclusive")])
def test_counterfactual_v2_patch_uses_behavior_not_just_pytest_exit(setup, baseline_line, outcome):
    parent, opts = setup
    accepted = {"test_sha256": review.checksum(PROPOSED), "red": True, "green": False,
                "red_total": 1, "red_nodes": [NODE]}
    patch = ("diff --git a/src/example/__init__.py b/src/example/__init__.py\n"
             "--- a/src/example/__init__.py\n+++ b/src/example/__init__.py\n"
             "@@ -1,2 +1,2 @@\n def label():\n-    return 'old'\n+" + baseline_line + "\n").encode()
    result = review.own_test_evidence(parent, opts, PROPOSED, {}, accepted, b"", patch)
    assert result["v2_patch_outcome"] == outcome
    assert result["v2_patch_failure_nodes"] == ([NODE] if outcome == "stable_behavior_failure" else [])


def test_unchanged_source_and_unaccepted_test_remain_scorable(setup):
    parent, opts = setup
    own = review.own_test_evidence(parent, opts, b"", {}, {"red": False, "green": False}, b"", b"")
    assert not own["locked"] and not own["stable_candidate_green"] and own["oracle"] == []
    assert own["v2_patch_outcome"] == "unmeasured" and own["baseline_patch"] == []
    with pytest.raises(ValueError, match="Uncertified"):
        review.own_test_evidence(parent, opts, b"", {SOURCE: "wrong = True"}, {"red": False, "green": False}, b"", b"")


def test_replay_checks_exact_actions_tokens_file_bytes_and_locked_red(setup, tmp_path):
    from bench import harness_v3
    parent, opts = setup
    acts = iter([{"tool": "read", "path": SOURCE},
                 {"tool": "write", "path": review.TEST, "text": PROPOSED.decode()},
                 {"tool": "edit", "path": SOURCE, "old": "'old'", "new": "'new'"},
                 {"tool": "test", "target": review.TEST},
                 {"tool": "finish"}])
    class Backend:
        @staticmethod
        def count(messages):
            return len(json.dumps(messages))

        @classmethod
        def decide(cls, messages, max_tokens):
            return {"text": json.dumps(next(acts)), "input_tokens": cls.count(messages), "output_tokens": 8}

    case = {"project": "example", "prompt": "label() should now return 'new'.", "src_root": "src/example"}
    limits = {"max_steps": 8, "max_output": 128, "token_budget": 96000}
    path = tmp_path / "trial.jsonl"
    with sandbox.workspace(parent, **opts) as ws:
        summary = harness_v3.run(ws, "Project example. Package source src/example.\n" + case["prompt"], "C",
                                 path, backend=Backend, **limits)
        patch = ws.diff().encode()
    events = [json.loads(line) for line in path.read_bytes().split(b"\n") if line]
    result = {"summary": summary, "behavior": summary["behavior"]}
    def recheck(trace=events, proposed=PROPOSED):
        with sandbox.workspace(parent, **opts) as ws:
            return review.replay(trace, case, limits, result, patch, proposed, ws, Backend.count)
    assert recheck() == 5 and summary["status"] == "submitted"
    with pytest.raises(ValueError, match="Deposited test"):
        recheck(proposed=PROPOSED.replace(b"new", b"forged"))
    forged = copy.deepcopy(events)
    forged[1]["input_tokens"] += 1
    with pytest.raises(ValueError, match="Input token count"):
        recheck(trace=forged)
    forged = copy.deepcopy(events)
    forged[2]["meta"]["behavior_red"]["accepted"] = False
    with pytest.raises(ValueError, match="Tool evidence"):
        recheck(trace=forged)


def test_audit_outputs_stay_in_round_three():
    from bench import round3
    for name in ("reference", "round2"):
        with pytest.raises(ValueError):
            review.publish(round3.ROOT / "results" / name, "audit.json", {})
