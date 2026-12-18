"""Paired, test-first study on the unchanged Round 2 Coder V2-C cases."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import traceback
import uuid

from . import corpus, experiment, models_v2, sandbox

ROOT = experiment.ROOT
BASE = "1324ba50787e7958edfc0835f8d5af973e797d2b"
ARM = "coder-v3c"
BASELINE = "coder-v2c"
LIMITS = {"max_steps": 24, "token_budget": 96000, "max_output": 640}
ARTIFACTS = {"trajectory.jsonl": "trajectory_sha256", "submission.patch": "submission_sha256",
             "authored_regression.py": "proposed_test_sha256"}
RUNTIME = ("python", "pytest_python", "mlx_version", "mlx_lm_version", "cpu", "device", "platform")


def output_dir(location):
    allowed = ROOT.resolve() / "results/round3"
    path = Path(location).resolve()
    if allowed.resolve() != allowed or not path.is_relative_to(allowed):
        raise ValueError(f"Choose a location within {allowed}")
    return path


def verify_archives():
    """Match every archived file and path (including untracked extras) to the original Git trees."""
    records = {}
    for name in ("reference", "round2"):
        prefix = "results/" + name
        root = ROOT / prefix
        if root.is_symlink() or not root.is_dir():
            raise ValueError(f"Unexpected archive directory {prefix}")
        expected = {}
        for line in subprocess.check_output(["git", "ls-tree", "-rz", BASE, "--", prefix], cwd=ROOT).split(b"\0"):
            if line:
                info, file = line.split(b"\t", 1)
                expected[file.decode()] = info.split()[2].decode()
        actual = {}
        for file in root.rglob("*"):
            if file.is_symlink():
                raise ValueError(f"Unexpected archived symlink {file}")
            if file.is_file():
                blob = file.read_bytes()
                actual[str(file.relative_to(ROOT))] = hashlib.sha1(
                    f"blob {len(blob)}\0".encode() + blob).hexdigest()
        if not expected or expected != actual:
            raise ValueError(f"Prior archive differs from {BASE}:{prefix}")
        tree = subprocess.check_output(["git", "rev-parse", BASE + ":" + prefix], cwd=ROOT, text=True).strip()
        records[name] = {"tree": tree, "files": len(actual)}
    return records


def design(cases):
    baseline = ROOT / "results/round2/protocol.json"
    prior = json.loads(baseline.read_bytes())
    if prior["cases"] != [case["id"] for case in cases] or len(set(prior["cases"])) != 25:
        raise ValueError("Changed cases or ordering")
    if prior["case_digest"] != experiment.digest(json.dumps(cases, sort_keys=True).encode()):
        raise ValueError("Changed corpus manifest")
    if prior["arms"][BASELINE] != {"model": "coder", "group": "C", "features": None,
                                   "harness": "v2", "limits": LIMITS}:
        raise ValueError("Unmatched comparison configuration")
    if prior["models"]["coder"] != models_v2.get_backend("coder").metadata:
        raise ValueError("Changed coder revision or file lock")
    sources = dict(prior["sources"])
    for name, digest in sources.items():
        if digest != experiment.digest((ROOT/name).read_bytes()):
            raise ValueError(f"Changed shared implementation {name}")
    for name in ("bench/round3.py", "bench/harness_v3.py"):
        sources[name] = experiment.digest((ROOT/name).read_bytes())
    for case in cases:
        if any(digest != experiment.digest((ROOT/case["patch_dir"]/file).read_bytes())
               for file, digest in prior["patch_digests"][case["id"]].items()):
            raise ValueError("Changed external judge fixture")
    return {
        "study": "Mini-RepoBench Round 3", "schema": 3, "arm": ARM, "baseline_arm": BASELINE,
        "baseline_commit": BASE, "baseline_protocol_sha256": experiment.digest(baseline.read_bytes()),
        "archives": verify_archives(), "model": prior["models"]["coder"], "decoding": prior["decoding"],
        "limits": LIMITS, "cases": prior["cases"], "case_digest": prior["case_digest"],
        "patch_digests": prior["patch_digests"], "sources": sources,
        "intervention": "Write an issue-driven regression before source editing. Require a reproducible "
                        "behavior failure twice on parent; lock test text. Verify the same test on candidate "
                        "and retain V2-C public/diff gate. Budget cutoffs go to the same external source-only judge.",
        "primary": "External public and hidden judge both green, including at budget cutoff; denominator 25.",
        "secondary": "Paired gains/losses in resolved and public-green nonempty patches, authored test, "
                     "accepted stable red, final same-test green, red-green with hidden failure, "
                     "and per-trial turns/logical tokens/seconds. Prior subgroup of 13 nonempty public-green "
                     "unresolved Coder V2-C submissions. Stable red measures observed test behavior, not intent.",
        "comparison": "Use the 25 existing independently audited Coder V2-C submissions in their pinned "
                      "Round 2 archive. Fresh model context per intervention trial; first completed judgment only.",
    }


def check_protocol(spec, cases):
    expected = design(cases)
    if {k:v for k,v in spec.items() if k != "runtime"} != expected:
        raise ValueError("Frozen Round 3 protocol mismatch")
    if set(spec.get("runtime", {})) != set(RUNTIME):
        raise ValueError("Missing runtime provenance")


def freeze(root, cases):
    expected = design(cases)
    runtime = experiment.protocol(cases)
    expected["runtime"] = {k: runtime[k] for k in RUNTIME}
    prior = json.loads((ROOT/"results/round2/protocol.json").read_bytes())
    for k in ("python", "pytest_python", "mlx_version", "mlx_lm_version"):
        if expected["runtime"][k] != prior[k]:
            raise ValueError("Runtime version differs from baseline: " + k)
    path = root / "protocol.json"
    if path.exists():
        if expected != json.loads(path.read_bytes()):
            raise ValueError("Inputs changed since protocol freeze; use a fresh Round 3 directory")
    else:
        tmp = root / (".protocol-" + uuid.uuid4().hex)
        experiment.dump(tmp, expected)
        os.replace(tmp, path)
    return expected


def finished(directory):
    if not directory.exists():
        return False
    if directory.is_symlink() or not (directory/"result.json").is_file():
        raise ValueError(f"Unexpected incomplete published trial: {directory}")
    result = json.loads((directory/"result.json").read_bytes())
    for name, key in ARTIFACTS.items():
        path = directory/name
        if path.is_symlink() or not path.is_file() or experiment.digest(path.read_bytes()) != result.get(key):
            raise ValueError(f"Changed published artifact {path}")
    return True


def perform(case, stage, backend):
    from . import harness_v3
    start = time.monotonic()
    utc = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(prefix="mrb-r3-parent-") as tmp:
        parent = corpus.snapshot(case, Path(tmp)/"parent")
        with sandbox.workspace(parent, source_dirs=[case["src_root"]], python=corpus.python(),
                               public_target=case["public_nodes"]) as ws:
            issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
            summary = harness_v3.run(ws, issue, "C", stage/"trajectory.jsonl", backend=backend, **LIMITS)
            changes = ws.changes()
            (stage/"submission.patch").write_bytes(ws.diff().encode())
            test = ws.root/harness_v3.TEST_PATH
            (stage/"authored_regression.py").write_bytes(test.read_bytes() if test.is_file() else b"")
        if summary["status"] not in {"submitted","step_limit","token_limit"} or summary["turns"] < 2:
            raise RuntimeError(f"Incomplete model attempt: {summary['status']}, {summary['turns']} turns")
        judge = experiment.verdict(case, parent, changes)
    result = {"case": case["id"], "arm": ARM, "group": "C", "summary": summary, "behavior": summary["behavior"],
              "judge": judge, "started_utc": utc, "elapsed_seconds": time.monotonic() - start}
    result.update({key:experiment.digest((stage/name).read_bytes()) for name,key in ARTIFACTS.items()})
    return result


def run(root, cases):
    arm_root = output_dir(root/ARM)
    arm_root.mkdir(exist_ok=True)
    pending = [c for c in cases if not finished(arm_root/c["id"])]
    if not pending:
        return 0
    backend = models_v2.get_backend("coder")
    backend.verify(download=False)
    backend.decide([{"role":"user", "content":"Say OK."}], 3)
    errors = 0
    for case in pending:
        stage = output_dir(root/".attempts") / (case["id"]+"-"+uuid.uuid4().hex)
        stage.mkdir(parents=True)
        try:
            result = perform(case, stage, backend)
            experiment.dump(stage/"result.json", result)
            stage.rename(arm_root/case["id"])
        except Exception:
            errors += 1
            detail = traceback.format_exc()
            experiment.dump(stage/"error.json", {"case": case["id"], "error": detail})
            print(detail, flush=True)
            continue
        print(ARM, case["id"], result["summary"]["status"], result["behavior"]["red"], result["behavior"]["green"],
              result["judge"]["resolved"], result["summary"]["turns"], result["summary"]["tokens"], flush=True)
    return int(bool(errors))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=ROOT/"results/round3")
    p.add_argument("--freeze", action="store_true")
    args = p.parse_args()
    root = output_dir(args.out)
    root.mkdir(parents=True, exist_ok=True)
    locks = ROOT/".cache/locks"
    locks.mkdir(parents=True, exist_ok=True)
    with (locks/experiment.digest(str(root).encode())).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cases = corpus.cases()
        freeze(root, cases)
        if args.freeze:
            print("Frozen", root/"protocol.json", flush=True)
            return 0
        return run(root, cases)


if __name__ == "__main__":
    raise SystemExit(main())
