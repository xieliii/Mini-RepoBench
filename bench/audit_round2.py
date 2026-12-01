"""Replay round-two trial tools, verify inference ledgers and rejudge archived submissions."""
from __future__ import annotations

import argparse
import fcntl
from hashlib import sha1
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from . import audit, corpus, harness, models_v2, round2, sandbox
from .audit import checksum, read, require


ROOT = Path(__file__).resolve().parents[1]
REFERENCE = "16c475f81d82a297f8338296166f2be2f851bf49"
REFERENCE_DIR = "results/reference"
SOURCES = {"bench/round2.py", "bench/harness.py", "bench/harness_v2.py", "bench/models_v2.py",
           "bench/models_v2.json", "bench/sandbox.py", "bench/corpus.py"}
END_STATES = {"submitted", "step_limit", "token_limit"}


def safe_output(path):
    path = Path(path)
    for candidate in (path.absolute(), path.resolve()):
        parts = [part.casefold() for part in candidate.parts]
        require(("results", "reference") not in zip(parts, parts[1:]), "Reference results are immutable")
    resolved = path.resolve()
    if resolved.is_relative_to(ROOT):
        require(resolved.is_relative_to((ROOT / "results/round2").resolve()), "Use a separate Round 2 results directory")
    return resolved


def check_reference(commit, tree):
    require(commit == REFERENCE, "Unexpected frozen reference commit")
    def git(*args):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(ROOT), *args])
    require(git("rev-parse", f"{commit}:{REFERENCE_DIR}").decode().strip() == tree, "V1 tree ID differs")
    git("diff", "--quiet", commit, "--", REFERENCE_DIR)
    entries = git("ls-tree", "-rz", commit, "--", REFERENCE_DIR).split(b"\0")
    paths = set()
    for entry in filter(None, entries):
        info, path = entry.decode().split("\t", 1)
        mode, kind, blob = info.split()
        file = ROOT / path
        require(kind == "blob" and mode in ("100644", "100755") and file.is_file() and not file.is_symlink(),
                "Unexpected V1 file: " + path)
        data = file.read_bytes()
        actual = sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        require(actual == blob, "Changed V1 bytes: " + path)
        paths.add(file)
    on_disk = {p for p in (ROOT / REFERENCE_DIR).rglob("*") if not p.is_dir() or p.is_symlink()}
    require(paths == on_disk, "Untracked or missing V1 artifacts")
    return {"commit": commit, "tree": tree, "verified_blobs": len(paths)}


def check_protocol(spec, cases):
    require(spec["cases"] == [c["id"] for c in cases] and 25 <= len(set(spec["cases"])) == len(cases) <= 30,
            "Unexpected corpus or case ordering")
    require(spec["case_digest"] == checksum(json.dumps(cases, sort_keys=True).encode()), "Case manifest mismatch")
    for case in cases:
        audit.check_public_brief(case)
        hashes = spec["patch_digests"][case["id"]]
        require(set(hashes) == {"tests.patch", "source.patch"}, "Missing oracle fingerprints")
        for name, digest in hashes.items():
            require(checksum((ROOT / case["patch_dir"] / name).read_bytes()) == digest, "Changed oracle " + case["id"])
    require(SOURCES.issubset(spec["sources"]), "Missing round-two protocol source hashes")
    for name, digest in spec["sources"].items():
        path = (ROOT / name).resolve()
        require(path.is_relative_to(ROOT) and checksum(path.read_bytes()) == digest, "Changed protocol source: " + name)
    require(set(spec["models"]) == {"general", "coder"}, "Missing model locks")
    for key, metadata in spec["models"].items():
        require(metadata == models_v2.get_backend(key).metadata, "Model or tokenizer revision differs: " + key)
    require(spec["arms"] == round2.ARMS and spec["arm_order"] == list(round2.ARMS)
            and spec["decoding"] == "greedy" and spec["limits"] == round2.LIMITS,
            "Arm schedule or common limits differ from frozen design")
    for name, config in spec["arms"].items():
        require(re.fullmatch(r"[a-z][a-z0-9-]*", name) and config["model"] in spec["models"]
                and config["harness"] in ("v1", "v2") and config["group"] in ("A", "B", "C"),
                "Invalid arm: " + name)
        require(set(config["limits"]) == {"max_steps", "max_output", "token_budget"} and
                all(type(v) is int and v > 0 for v in config["limits"].values()), "Invalid budget")
    reference = check_reference(spec["reference_commit"], spec["reference_tree"])
    baseline = read(ROOT / REFERENCE_DIR / "protocol.json")
    require(all(spec[k] == baseline[k] for k in ("cases", "case_digest", "patch_digests")),
            "Corpus differs from Round 1")
    require(all(spec["sources"].get(name) == digest for name, digest in baseline["sources"].items()),
            "A shared Round 1 dependency changed")
    return reference


def tokenizer_counter(alias):
    # Independent HF implementation on the arm's pinned and hash-verified local snapshot.
    from transformers import AutoTokenizer
    path = models_v2.get_backend(alias).verify(download=False)
    tok = AutoTokenizer.from_pretrained(str(path), trust_remote_code=False, local_files_only=True)

    def count(messages):
        rendered = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        return len(tok.encode(rendered, add_special_tokens=False))
    return count


def _stable_test_text(text):
    text = re.sub(r"(?<= in )\d+(?:\.\d+)?s\b", "<time>", text)
    text = re.sub(r"\bat 0x[0-9a-fA-F]+\b", "at <address>", text)
    return re.sub(r"\bmrb-work-[\w-]+/repo\b", "<snapshot>", text)


def _tool_details(details):
    result = dict(details)
    for name in ("test", "gate"):
        if name in result:
            result.pop("raw_observation_chars", None)  # Elapsed-time text can change character width.
            stage = dict(result[name])
            stage.pop("seconds", None)
            if "output" in stage:
                stage["output"] = _stable_test_text(stage["output"])
            result[name] = stage
    return result


def _same_test_evidence(new, old):
    def signature(judgment):
        stages = []
        for name in ("public", "hidden"):
            result = judgment[name]
            failing = sorted(re.findall(r"(?m)^(?:FAILED|ERROR) (tests/\S+)", result["output"]))
            stages.append((result["code"], result["counts"], failing))
        return judgment["resolved"], stages
    return signature(new) == signature(old)


def replay(events, case, config, summary, patch, workspace, counter):
    init, *turns, finish = events
    group, limits = config["group"], config["limits"]
    v2 = config["harness"] == "v2"
    max_steps = limits["max_steps"]
    issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
    if v2:
        from . import harness_v2
        tools = harness_v2.Tools(workspace, issue, group, max_steps=max_steps, features=config.get("features"))
        expected = tools.initial_messages()
        require(init["features"] == config.get("features"), "Wrong component switches")
    else:
        tools = harness.Tools(workspace, issue, group)
        expected = tools.initial_messages()
        expected[0]["content"] += f" You have at most {max_steps} actions. Each JSON reply uses one action."
    require(init["messages"] == expected and init["version"] == (2 if v2 else 1) and init["event"] == "init"
            and init["group"] == group and init["limits"] == limits, "Wrong initial prompt or trial configuration")
    require(finish == {"event": "finish", **summary} and 2 <= len(turns) == summary["turns"] <= max_steps
            and summary["status"] in END_STATES, "Incomplete trajectory")
    messages = list(init["messages"])
    inputs = outputs = reflections = gates = 0
    status = "continue"
    for step, turn in enumerate(turns, 1):
        require(status != "submitted" and turn["event"] == "turn" and turn["step"] == step, f"Unexpected turn {step}")
        in_used, out_used, meta = turn["input_tokens"], turn["output_tokens"], turn["meta"]
        require(type(in_used) is int and in_used > 0 and meta["counted_input"] == in_used, "Unverified input ledger")
        if counter:
            require(counter(messages) == in_used, f"Re-tokenized input differs on turn {step}")
        cap = min(limits["max_output"], limits["token_budget"] - inputs - outputs - in_used)
        require(cap == meta["output_cap"] and type(out_used) is int and 0 <= out_used <= cap and cap > 0,
                f"Invalid output budget on turn {step}")
        inputs += in_used
        outputs += out_used
        remaining = max_steps - step
        raw = turn["assistant"]
        if v2:
            action, observed, ok, details, status = tools.step(raw, step, remaining)
        else:
            action, observed, ok, details, status = tools.step(raw)
            observed += f"\n[{remaining} actions remaining]"
        require(action == turn["action"] and ok == turn["ok"], f"Raw action or tool result differs on turn {step}")
        require(meta["changed_paths"] == sorted(workspace.changes()), f"Edited paths differ on turn {step}")
        logged = {k: v for k, v in meta.items() if k not in ("counted_input", "output_cap", "changed_paths")}
        require(_tool_details(logged) == _tool_details(details), f"Replay metadata differs on turn {step}")
        dynamic = "gate" in details or "test" in details
        returned = turn["observation"]
        require((_stable_test_text(observed) == _stable_test_text(returned)) if dynamic else observed == returned,
                f"Visible observation differs on turn {step}")
        reflections += bool(meta["reflection"])
        gates += "gate" in meta
        messages.extend([{"role": "assistant", "content": raw}, {"role": "user", "content": returned}])
    require((status == "submitted") == (summary["status"] == "submitted"), "Submission state differs")
    if summary["status"] == "step_limit":
        require(len(turns) == max_steps, "Stopped before step limit")
    elif summary["status"] == "token_limit" and counter:
        require(inputs + outputs + counter(messages) >= limits["token_budget"], "Stopped before token limit")
    require((inputs, outputs, inputs + outputs) == (summary["input_tokens"], summary["output_tokens"], summary["tokens"]),
            "Incorrect trial token totals")
    require((reflections, gates) == (summary["reflection_count"], summary["gate_checks"]), "Incorrect mechanism totals")
    require(sorted(workspace.changes()) == summary["changed_paths"], "Incorrect final edit list")
    audit.check_patch(patch, summary["changed_paths"], case["src_root"])
    require(workspace.diff().encode() == patch, "Raw-action replay differs from deposited patch")
    return len(turns)


def check_clocks(events, result):
    times = [e["seconds"] for e in events if e["event"] == "turn"]
    solver = result["summary"]["seconds"]
    elapsed = result["elapsed_seconds"]
    require(all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in [*times, solver, elapsed]),
            "Invalid archived duration")
    # Per-turn and solver clocks are rounded to 0.1 ms; allow for their cumulative rounding.
    require(sum(times) <= solver + (len(times) + 1) * 0.0001 and solver <= elapsed + 0.0001,
            "Archived stage clocks are inconsistent")


def check_trial(directory, arm, config, case, counter):
    result = read(directory / "result.json")
    require((result["case"], result["group"], result["arm"]) == (case["id"], config["group"], arm), "Trial identity mismatch")
    trace = (directory / "trajectory.jsonl").read_bytes()
    patch = (directory / "submission.patch").read_bytes()
    require((result["trajectory_sha256"], result["submission_sha256"]) == (checksum(trace), checksum(patch)),
            "Trial artifact checksum mismatch")
    events = [json.loads(line) for line in trace.split(b"\n") if line]
    check_clocks(events, result)
    with tempfile.TemporaryDirectory(prefix="mrb-round2-audit-") as td:
        parent = corpus.snapshot(case, Path(td) / "parent")
        opts = dict(source_dirs=[case["src_root"]], python=corpus.python(), public_target=case["public_nodes"])
        with sandbox.workspace(parent, **opts) as ws:
            steps = replay(events, case, config, result["summary"], patch, ws, counter)
            changes = ws.changes()
        new = sandbox.judge(parent, changes=changes, test_patch=ROOT / case["patch_dir"] / "tests.patch",
                            hidden_target=case["hidden_nodes"], **opts)
        require(_same_test_evidence(new, result["judge"]), "Independent adjudication differs")
    return {"case": case["id"], "passed": True, "requests": steps, "resolved": new["resolved"],
            "result_sha256": checksum((directory / "result.json").read_bytes())}


def _write(path, data):
    safe_output(path)
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    Path(f.name).replace(path)


def publish_arm(out, spec, fingerprint, arm, result, reference):
    # Multiple subset audits can finish in any order. Preserve independent evidence for each arm.
    out = safe_output(out)
    lock = ROOT / ".cache" / "locks" / ("audit-" + checksum(os.fsencode(out)))
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        path = out / "audit.json"
        record = read(path) if path.exists() else {"protocol_sha256": fingerprint, "arms": {}}
        require(record["protocol_sha256"] == fingerprint, "Prior audit belongs to another protocol")
        record["arms"][arm] = result
        verified = list(record["arms"].values())
        record.update(reference=reference, complete=set(record["arms"]) == set(spec["arms"]),
                      passed=all(v["passed"] for v in verified) and set(record["arms"]) == set(spec["arms"]))
        for field in ("traces_verified", "requests_reconstructed", "requests_retokenized", "submissions_rejudged"):
            record[field] = sum(v[field] for v in verified)
        _write(path, record)


def run(out, arms=(), check_tokens=False, controls=False):
    out = safe_output(out)
    path = out / "protocol.json"
    fingerprint = checksum(path.read_bytes())
    spec = read(path)
    cases = corpus.cases()
    reference = check_protocol(spec, cases)
    selected = list(dict.fromkeys(arms or spec["arms"]))
    require(set(selected).issubset(spec["arms"]), "Unknown arm selection")
    if controls:
        records = []
        for case in cases:
            try:
                records.append(audit.calibrate_case(case, spec["patch_digests"][case["id"]]))
            except Exception as exc:
                records.append({"id": case["id"], "passed": False, "error": f"{type(exc).__name__}: {exc}"})
        passed = sum(r["passed"] for r in records)
        summary = {"cases": len(records), "verified_pairs": passed,
                   "empty_resolved": sum(r.get("empty", {}).get("resolved", False) for r in records),
                   "oracle_resolved": sum(r.get("oracle", {}).get("resolved", False) for r in records)}
        _write(out / "controls.json", {"purpose": "shared external judge controls", "protocol_sha256": fingerprint,
                                        "applies_to_arms": sorted(spec["arms"]), "summary": summary, "cases": records})
        print(json.dumps(summary), flush=True)
        return passed == len(cases)
    counters = {}
    all_valid = True
    for name in selected:
        config = spec["arms"][name]
        alias = config["model"]
        if check_tokens and alias not in counters:
            counters[alias] = tokenizer_counter(alias)
        rows = []
        for case in cases:
            try:
                rows.append(check_trial(out / name / case["id"], name, config, case, counters.get(alias)))
            except Exception as exc:
                rows.append({"case": case["id"], "passed": False, "error": f"{type(exc).__name__}: {exc}"})
                print(name, case["id"], rows[-1]["error"], flush=True)
        unexpected = sorted(p.parent.name for p in (out / name).glob("*/result.json")
                            if p.parent.name not in spec["cases"])
        valid = [r for r in rows if r["passed"]]
        requests = sum(r["requests"] for r in valid)
        passed = not unexpected and len(valid) == len(cases)
        record = {"passed": passed, "unexpected_cases": unexpected, "cases": rows, "model": alias, "revision": spec["models"][alias]["revision"],
                  "traces_verified": len(valid), "submissions_rejudged": len(valid), "requests_reconstructed": requests,
                  "requests_retokenized": requests if check_tokens else 0}
        publish_arm(out, spec, fingerprint, name, record, reference)
        print(name, f"{len(valid)}/{len(rows)} traces replayed and rejudged", flush=True)
        all_valid &= passed
    return all_valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results/round2")
    parser.add_argument("--arm", action="append", default=[], help="Repeat to select multiple arms; default all")
    parser.add_argument("--check-tokens", action="store_true", help="Re-tokenize every input with the arm's locked tokenizer")
    parser.add_argument("--controls", action="store_true", help="Run the shared negative and positive judge controls only")
    args = parser.parse_args()
    return int(not run(args.out, args.arm, args.check_tokens, args.controls))


if __name__ == "__main__":
    raise SystemExit(main())
