"""Replay Round 3 actions and independently grade source, red tests and fixed-source controls."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import tempfile

from . import audit, audit_round2 as r2, corpus, sandbox
from .audit import checksum, read, require


ROOT = Path(__file__).resolve().parents[1]
ARM = "coder-v3c"
TEST = "tests/test_agent_repro.py"


def artifact_test(ws):
    path = ws.root / TEST
    return path.read_bytes() if path.is_file() else b""


def normalized_details(value):
    """Normalize volatile pytest fields, preserving model text, test source and edit data."""
    if isinstance(value, list):
        return [normalized_details(v) for v in value]
    if not isinstance(value, dict):
        return value
    result = {k: normalized_details(v) for k, v in value.items()}
    if "code" in result and ("output" in result or "target" in result):
        if "output" in result:
            result["output"] = r2._stable_test_text(result["output"])
        seconds = result.pop("seconds", None)
        if seconds is not None:
            require(isinstance(seconds, (float, int)) and math.isfinite(seconds) and seconds >= 0,
                    "Invalid pytest duration")
    if any(k in result for k in ("gate", "test", "behavior_red")):
        result.pop("raw_observation_chars", None)
    return result


def replay(events, case, limits, result, patch, proposed, ws, counter):
    from . import harness_v3

    summary = result["summary"]
    first, *turns, last = events
    issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
    tools = harness_v3.Tools(ws, issue, "C", max_steps=limits["max_steps"])
    messages = tools.initial_messages()
    require(first["event"] == "init" and first["version"] == 3 and first["group"] == "C"
            and first["features"] is None and first["limits"] == limits and messages == first["messages"],
            "Wrong initial prompt or frozen trial settings")
    require(last == {"event": "finish", **summary} and 2 <= len(turns) == summary["turns"] <= limits["max_steps"]
            and summary["status"] in r2.END_STATES, "Incomplete trajectory")
    inputs = outputs = gates = reflections = 0
    status = "continue"
    locked = None
    lock_step = None
    first_edit = None
    for i, turn in enumerate(turns, 1):
        require(turn["event"] == "turn" and turn["step"] == i and status == "continue", f"Unexpected turn {i}")
        meta = turn["meta"]
        amount = counter(messages)
        require(type(turn["input_tokens"]) is int and amount == turn["input_tokens"] == meta["counted_input"]
                and amount > 0, f"Input token count differs on turn {i}")
        inputs += amount
        cap = min(limits["max_output"], limits["token_budget"] - inputs - outputs)
        used = turn["output_tokens"]
        require(cap == meta["output_cap"] and cap > 0 and type(used) is int and 0 <= used <= cap,
                f"Invalid output budget on turn {i}")
        outputs += used
        before = ws.changes()
        action, observation, ok, details, status = tools.step(turn["assistant"], i, limits["max_steps"] - i)
        after = ws.changes()
        require(action == turn["action"] and ok == turn["ok"] and meta["changed_paths"] == sorted(after),
                f"Tool action or source changes differ on turn {i}")
        logged = {k: v for k, v in meta.items() if k not in ("counted_input", "output_cap", "changed_paths")}
        require(normalized_details(logged) == normalized_details(details), f"Tool evidence differs on turn {i}")
        dynamic = any(k in details for k in ("test", "gate", "behavior_red"))
        normalize = r2._stable_test_text if dynamic else str
        require(normalize(observation) == normalize(turn["observation"]), f"Visible observation differs on turn {i}")
        if details.get("behavior_red", {}).get("accepted"):
            require(not after and lock_step is None, "Red certification must precede all edits")
            locked = artifact_test(ws)
            require(locked and checksum(locked) == details["behavior_red"]["sha256"], "Wrong locked test digest")
            lock_step = i
        if before != after:
            require(lock_step is not None and lock_step < i, "Source edit without prior stable red")
            if first_edit is None:
                first_edit = i
        if locked is not None:
            require(locked == artifact_test(ws), "Frozen test changed after certification")
        gates += int("gate" in details)
        reflections += int(details["reflection"])
        messages.extend([{"role": "assistant", "content": turn["assistant"]},
                         {"role": "user", "content": turn["observation"]}])

    require(status in ("continue", "submitted") and (status == "submitted") == (summary["status"] == "submitted"),
            "Submission state differs")
    if summary["status"] == "step_limit":
        require(len(turns) == limits["max_steps"], "Premature step cutoff")
    if summary["status"] == "token_limit":
        require(inputs + outputs + counter(messages) >= limits["token_budget"], "Premature token cutoff")
    require((inputs, outputs, inputs + outputs) == (summary["input_tokens"], summary["output_tokens"], summary["tokens"])
            and (gates, reflections) == (summary["gate_checks"], summary["reflection_count"]), "Incorrect ledger totals")
    behavior = tools.behavior()
    require(behavior == summary["behavior"] == result["behavior"] and behavior["red_step"] == lock_step
            and behavior["first_edit_step"] == first_edit, "Behavior summary differs from replay")
    require((locked is not None) == behavior["red"] and artifact_test(ws) == proposed, "Deposited test differs")
    require(summary["changed_paths"] == sorted(ws.changes()), "Final paths differ")
    audit.check_patch(patch, summary["changed_paths"], case["src_root"])
    require(patch == ws.diff().encode(), "Deposited source patch differs")
    if status == "submitted":
        require(behavior["red"] and behavior["green"] and bool(patch), "Submission without red/green source")
    return len(turns)


def red_matches(run, nodes, total):
    counts = run["counts"]
    failures = re.findall(r"(?m)^FAILED (.+)$", run["output"])
    # A parametrization ID can contain spaces and literal " - " text.
    accounted = {n for n in nodes if any(line == n or line.startswith(n + " - ") for line in failures)}
    return (run["code"] == 1 and 0 < counts.get("failed", 0) == len(nodes) == len(failures)
            and set(counts) <= {"failed", "passed"} and sum(counts.values()) == total and accounted == set(nodes))


def failure_sites(run):
    # Compare the terminal Python location and exception kind across isolated executions.
    # Pytest truncates the one-line summary, so keep the short traceback for verification.
    locations = []
    for block in re.split(r"(?m)^_{2,} .+? _{2,}\s*$", run["output"])[1:]:
        frames = re.findall(r"(?m)^([^\n:]+\.py):(\d+):", block)
        errors = re.findall(r"(?m)^E\s+([^\n]+)", block)
        if frames and errors:
            cause = errors[-1].split(":", 1)[0].split(" ", 1)[0]
            locations.append([*frames[-1], cause])
    return locations


def probe(parent, opts, proposed, nodes, changes, source_patch=None):
    with sandbox.workspace(parent, **opts) as ws:
        if source_patch:
            corpus.apply(ws.root, source_patch)
        else:
            for path, body in changes.items():
                ws.write(path, body)
        ws.write(TEST, proposed.decode())
        require(artifact_test(ws) == proposed, "Independent fixture changed the proposed test bytes")
        run = ws.pytest(TEST)
        if sandbox.green(run):
            run["red_nodes_check"] = ws.pytest(nodes)
        return run


def own_test_evidence(parent, opts, proposed, changes, behavior, oracle_patch, baseline_patch, archived_red=None):
    from .harness_v3 import _failures
    locked = behavior["red"]
    evidence = {"locked": locked, "stable_parent_red": False, "stable_candidate_green": False,
                "stable_oracle_green": False, "parent": [], "candidate": [], "oracle": [],
                "baseline_patch": [], "v2_patch_outcome": "unmeasured", "v2_patch_failure_nodes": []}
    if not locked:
        require(not changes and not behavior["green"], "Uncertified test accompanied by source edits or green")
        return evidence
    nodes, total = behavior["red_nodes"], behavior["red_total"]
    require(nodes and len(nodes) == len(set(nodes)) and all(n.startswith(TEST + "::") for n in nodes)
            and checksum(proposed) == behavior["test_sha256"], "Invalid certificate identity")
    patches = {"oracle": oracle_patch, "baseline_patch": baseline_patch}
    for phase in ("parent", "candidate", "oracle", "baseline_patch"):
        runs = [probe(parent, opts, proposed, nodes, changes if phase == "candidate" else {},
                      patches.get(phase)) for _ in range(2)]
        evidence[phase] = runs
        if phase == "parent":
            signatures = [failure_sites(r) for r in [*runs, *(archived_red or [])]]
            evidence["stable_parent_red"] = (all(red_matches(r, nodes, total) for r in runs)
                                             and all(sig == signatures[0] for sig in signatures)
                                             and len(signatures[0]) == len(nodes))
            continue
        green = all(sandbox.green(r) and r["counts"] == {"passed": total}
                    and sandbox.green(r["red_nodes_check"]) and r["red_nodes_check"]["counts"] == {"passed": len(nodes)}
                    for r in runs)
        if phase != "baseline_patch":
            evidence["stable_" + phase + "_green"] = green
            continue
        if green:
            evidence["v2_patch_outcome"] = "stable_green"
        else:
            left, right = [_failures(r, opts["source_dirs"]) for r in runs]
            if left and left == right and runs[0]["counts"] == runs[1]["counts"] and sum(runs[0]["counts"].values()) == total:
                evidence["v2_patch_outcome"] = "stable_behavior_failure"
                evidence["v2_patch_failure_nodes"] = [f[0] for f in left]
            else:
                evidence["v2_patch_outcome"] = "inconclusive"
    require(evidence["stable_parent_red"], "Independent parent executions did not reproduce the locked red nodes")
    require(evidence["stable_candidate_green"] == behavior["green"], "Final candidate green claim differs")
    return evidence


def check_trial(out, case, limits, counter):
    folder = out / ARM / case["id"]
    result = read(folder / "result.json")
    trace, patch, proposed = [(folder / name).read_bytes() for name in
                              ("trajectory.jsonl", "submission.patch", "authored_regression.py")]
    require(result["arm"] == ARM and result["case"] == case["id"] and result["group"] == "C", "Wrong trial identity")
    require([checksum(x) for x in (trace, patch, proposed)] == [result[k] for k in
            ("trajectory_sha256", "submission_sha256", "proposed_test_sha256")], "Artifact checksum mismatch")
    events = [json.loads(line) for line in trace.split(b"\n") if line]
    r2.check_clocks(events, result)
    with tempfile.TemporaryDirectory(prefix="mrb-r3-audit-") as tmp:
        parent = corpus.snapshot(case, Path(tmp) / "parent")
        opts = dict(source_dirs=[case["src_root"]], python=corpus.python(), public_target=case["public_nodes"])
        with sandbox.workspace(parent, **opts) as ws:
            n = replay(events, case, limits, result, patch, proposed, ws, counter)
            changes = ws.changes()
        private = ROOT / case["patch_dir"]
        judge = sandbox.judge(parent, changes=changes, test_patch=private / "tests.patch",
                              hidden_target=case["hidden_nodes"], **opts)
        require(r2._same_test_evidence(judge, result["judge"]), "Independent public/hidden judgment differs")
        behavior = result["behavior"]
        red_step = behavior["red_step"]
        observed = events[red_step]["meta"]["behavior_red"]["runs"] if red_step is not None else []
        baseline_patch = (ROOT / "results/round2/coder-v2c" / case["id"] / "submission.patch").read_bytes()
        own = own_test_evidence(parent, opts, proposed, changes, behavior,
                                (private / "source.patch").read_bytes(), baseline_patch, archived_red=observed)
    return {"case": case["id"], "passed": True, "requests": n, "resolved": judge["resolved"], "own_test": own,
            "result_sha256": checksum((folder / "result.json").read_bytes())}


def publish(out, filename, record):
    from .round3 import output_dir
    dest = output_dir(out) / filename
    with tempfile.NamedTemporaryFile("w", dir=dest.parent, delete=False, encoding="utf8") as tmp:
        json.dump(record, tmp, sort_keys=True, ensure_ascii=False, indent=2)
        tmp.write("\n")
    Path(tmp.name).replace(dest)


def run(out, controls=False):
    from . import round3
    out = round3.output_dir(out)
    spec_path = out / "protocol.json"
    spec = read(spec_path)
    cases = corpus.cases()
    round3.check_protocol(spec, cases)
    previous = read(ROOT / "results/round2/audit.json")
    prior_dir = ROOT / "results/round2"
    baseline_arm = spec["baseline_arm"]
    baseline_config = read(prior_dir / "protocol.json")["arms"][baseline_arm]
    baseline = previous["arms"][baseline_arm]
    baseline_rows = {row["case"]: row for row in baseline["cases"]}
    require(previous["passed"] and baseline["passed"] and
            [row["case"] for row in baseline["cases"] if row["passed"]] == spec["cases"],
            "Frozen paired baseline did not pass its own complete independent audit")
    header = {"protocol_sha256": checksum(spec_path.read_bytes()), "arm": ARM,
              "archives": round3.verify_archives(), "baseline_arm": spec["baseline_arm"],
              "baseline_audit_sha256": checksum((ROOT / "results/round2/audit.json").read_bytes())}
    counter = None if controls else r2.tokenizer_counter("coder")
    rows = []
    for case in cases:
        try:
            if controls:
                row = audit.calibrate_case(case, spec["patch_digests"][case["id"]])
            else:
                row = check_trial(out, case, spec["limits"], counter)
        except Exception as exc:
            row = {"case": case["id"], "passed": False, "error": f"{type(exc).__name__}: {exc}"}
            print(case["id"], row["error"], flush=True)
        if not controls:
            try:
                comparison = r2.check_trial(prior_dir / baseline_arm / case["id"], baseline_arm,
                                            baseline_config, case, counter)
                require(comparison == baseline_rows[case["id"]], "Contemporary V2-C replay differs from archived audit")
            except Exception as exc:
                comparison = {"case": case["id"], "passed": False, "error": f"{type(exc).__name__}: {exc}"}
                print(baseline_arm, case["id"], comparison["error"], flush=True)
            row["baseline_replay"] = comparison
        rows.append(row)
    valid = [r for r in rows if r["passed"]]
    passed = len(valid) == len(cases)
    if controls:
        counts = {"cases": len(rows), "verified_pairs": len(valid),
                  "empty_resolved": sum(r.get("empty", {}).get("resolved", False) for r in rows),
                  "oracle_resolved": sum(r.get("oracle", {}).get("resolved", False) for r in rows)}
        publish(out, "controls.json", {**header, "passed": passed, "summary": counts, "cases": rows})
    else:
        require(set(p.parent.name for p in (out / ARM).glob("*/result.json")) <= set(spec["cases"]),
                "Found unexpected official case")
        calls = sum(r["requests"] for r in valid)
        baseline_valid = [r["baseline_replay"] for r in rows if r["baseline_replay"]["passed"]]
        passed = passed and len(baseline_valid) == len(cases)
        counts = {"traces_verified": len(valid), "submissions_rejudged": len(valid), "requests_reconstructed": calls,
                  "requests_retokenized": calls, "baseline_traces_replayed": len(baseline_valid),
                  "baseline_submissions_rejudged": len(baseline_valid),
                  "baseline_requests_retokenized": sum(r["requests"] for r in baseline_valid)}
        publish(out, "audit.json", {**header, **counts, "complete": passed, "passed": passed, "cases": rows})
    print(json.dumps(counts), flush=True)
    return passed


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=ROOT / "results/round3")
    p.add_argument("--controls", action="store_true", help="Calibrate the shared external judge")
    p.add_argument("--check-tokens", action="store_true", help="Re-tokenize every input (always enabled during audit)")
    args = p.parse_args()
    return int(not run(args.out, controls=args.controls))


if __name__ == "__main__":
    raise SystemExit(main())
