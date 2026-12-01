"""Run the paired trials sequentially, publishing each finished trial atomically."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import traceback
import uuid

from . import corpus, harness, model, sandbox

ROOT = Path(__file__).resolve().parents[1]
LIMITS = {"max_steps": 14, "max_output": 640, "token_budget": 64000}
GROUPS = ("A", "B", "C")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def protocol(cases):
    files = ["bench/corpus.py", "bench/experiment.py", "bench/harness.py",
             "bench/model.py", "bench/sandbox.py", "corpus/requirements.txt", "scripts/inference-requirements.txt"]
    sources = {name: digest((ROOT / name).read_bytes()) for name in files}
    import importlib.metadata
    return {
        "model": model.REPO, "revision": model.REVISION, "weights_sha256": model.WEIGHTS_SHA256,
        "decoding": "greedy", "limits": LIMITS, "group_order": GROUPS,
        "cases": [c["id"] for c in cases],
        "case_digest": digest(json.dumps(cases, sort_keys=True).encode()),
        "patch_digests": {c["id"]: {p: digest((ROOT / c["patch_dir"] / p).read_bytes())
                                     for p in ["source.patch", "tests.patch"]} for c in cases},
        "sources": sources, "platform": platform.platform(), "python": platform.python_version(),
        "pytest_python": subprocess.check_output([str(corpus.python()), "--version"], text=True).strip(),
        "device": platform.machine(), "cpu": subprocess.check_output(
            ["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip() if sys.platform == "darwin" else platform.processor(),
        "mlx_lm_version": importlib.metadata.version("mlx-lm"),
        "mlx_version": importlib.metadata.version("mlx"),
    }


def verdict(case, snapshot, changes):
    return sandbox.judge(snapshot, changes=changes, source_dirs=[case["src_root"]],
                         python=corpus.python(), public_target=case["public_nodes"],
                         test_patch=ROOT / case["patch_dir"] / "tests.patch",
                         hidden_target=case["hidden_nodes"])


def perform(case, group, staging):
    from time import perf_counter

    started_utc = datetime.now(timezone.utc).isoformat()
    start = perf_counter()
    with tempfile.TemporaryDirectory(prefix="repobench-parent-") as tmp:
        snapshot = Path(tmp) / "parent"
        corpus.snapshot(case, snapshot)
        with sandbox.workspace(snapshot, source_dirs=[case["src_root"]], python=corpus.python(),
                               public_target=case["public_nodes"]) as ws:
            issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
            summary = harness.run(ws, issue, group, staging / "trajectory.jsonl", **LIMITS)
            changes = ws.changes()
            patch = ws.diff().encode("utf-8")
        (staging / "submission.patch").write_bytes(patch)
        judged = verdict(case, snapshot, changes)
    return {"case": case["id"], "group": group, "started_utc": started_utc, "summary": summary, "judge": judged,
            "elapsed_seconds": perf_counter() - start, "submission_sha256": digest(patch),
            "trajectory_sha256": digest((staging / "trajectory.jsonl").read_bytes())}


def run(cases, output):
    spec = protocol(cases)
    spec_path = output / "protocol.json"
    if spec_path.exists() and json.loads(spec_path.read_text()) != json.loads(json.dumps(spec)):
        raise ValueError("Inputs have changed. Choose a fresh --out directory for a new experiment.")
    dump(spec_path, spec)
    # Exclude model load and first Metal compilation time equally from all groups.
    model.decide([{"role": "user", "content": "Say OK."}], 3)
    failures = 0
    for group in GROUPS:
        for case in cases:
            parent = output / group
            parent.mkdir(exist_ok=True)
            final = parent / case["id"]
            if (final / "result.json").is_file():
                continue
            stage = output / ".attempts" / (group + "-" + case["id"] + "-" + uuid.uuid4().hex)
            stage.mkdir(parents=True)
            try:
                result = perform(case, group, stage)
                dump(stage / "result.json", result)
                if result["summary"]["turns"] < 2 or result["summary"]["status"] == "model_error":
                    raise RuntimeError("Incomplete model trajectory; retained as a failed attempt")
                stage.rename(final)
                print(group, case["id"], result["summary"]["status"], result["judge"]["resolved"],
                      round(result["elapsed_seconds"], 1), flush=True)
            except Exception:
                error = traceback.format_exc()
                dump(stage / "error.json", {"utc": datetime.now(timezone.utc).isoformat(), "error": error})
                failures += 1
                print(group, case["id"], error, file=sys.stderr, flush=True)
    return failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    lock_dir = ROOT / ".cache" / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with (lock_dir / digest(str(args.out.resolve()).encode())).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cases = corpus.cases()
        if not 25 <= len(cases) <= 30 or len({c["id"] for c in cases}) != len(cases):
            raise ValueError("Expected 25–30 unique, admitted cases")
        return bool(run(cases, args.out))


if __name__ == "__main__":
    sys.exit(main())
