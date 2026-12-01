"""Frozen, paired Round 2 study on the archived parent snapshots and judge."""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import traceback
import uuid

from . import corpus, experiment, harness, sandbox

ROOT = experiment.ROOT
BASE = "16c475f81d82a297f8338296166f2be2f851bf49"
LIMITS = {"max_steps": 24, "max_output": 640, "token_budget": 96000}


def arm(model, version, group, features=None):
    return {"model": model, "harness": version, "group": group, "features": features, "limits": LIMITS}


ARMS = {
    "general-v1c": arm("general", "v1", "C"),
    "general-edit-gate": arm("general", "v2", "C", "edit_gate"),
    "general-v2c": arm("general", "v2", "C"),
    "coder-v2a": arm("coder", "v2", "A"),
    "coder-map": arm("coder", "v2", "B", "map_only"),
    "coder-v2b": arm("coder", "v2", "B"),
    "coder-reflect": arm("coder", "v2", "C", "reflection_only"),
    "coder-v2c": arm("coder", "v2", "C"),
}


def output_dir(path):
    path = Path(path).resolve()
    allowed = ROOT.resolve() / "results" / "round2"
    if not path.is_relative_to(allowed):
        raise ValueError(f"Choose a Round 2 output directory within {allowed}")
    return path


def verify_reference():
    """Compare every byte and path with the original committed baseline, including extras."""
    prefix = "results/reference"
    expected = {}
    entries = subprocess.check_output(["git", "ls-tree", "-rz", BASE, "--", prefix], cwd=ROOT)
    for entry in entries.split(b"\0"):
        if entry:
            header, name = entry.split(b"\t", 1)
            expected[name.decode()] = header.split()[2].decode()
    actual = {}
    for path in (ROOT / prefix).rglob("*"):
        if path.is_symlink():
            raise RuntimeError("Unexpected link in reference")
        if path.is_file():
            data = path.read_bytes()
            actual[str(path.relative_to(ROOT))] = hashlib.sha1(
                b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if actual != expected or not expected:
        raise RuntimeError("Round 1 archive no longer matches its pinned Git tree")
    return subprocess.check_output(["git", "rev-parse", BASE + ":" + prefix], cwd=ROOT, text=True).strip()


def protocol(cases):
    from .models_v2 import get_backend
    if len(cases) != 25 or [c["id"] for c in cases] != json.loads(
            (ROOT / "results/reference/protocol.json").read_text())["cases"]:
        raise ValueError("Expected the 25 ordered Round 1 cases")
    spec = experiment.protocol(cases)
    for old in ("model", "revision", "weights_sha256", "group_order"):
        spec.pop(old)
    new = ["bench/round2.py", "bench/harness_v2.py", "bench/models_v2.py", "bench/models_v2.json"]
    spec["sources"].update({f: experiment.digest((ROOT / f).read_bytes()) for f in new})
    spec.update(study="Mini-RepoBench Round 2", schema=2, limits=LIMITS, arms=ARMS, arm_order=list(ARMS),
                models={k: get_backend(k).metadata for k in ("general", "coder")},
                reference_commit=BASE, reference_tree=verify_reference(),
                metrics={
                    "source_edit_success": "applied source edit actions / parsed source edit attempts",
                    "nonempty_patch": "nonempty final source patch / 25",
                    "valid_patch": "nonempty final source patch with green independent public judge / 25",
                    "resolved": "both external public and hidden suites green / 25",
                    "cost": "all trials, including cutoffs; cumulative input+output tokens; solver wall time",
                },
                design="Fixed corpus order. Fresh case context and parent; greedy local model. "
                       "No outcome-based replacement. Source-state grading at cutoff. "
                       "Frozen bridge arms estimate ordered, conditional mechanism increments.")
    return spec


def lock_protocol(output, cases):
    spec = protocol(cases)
    path = output / "protocol.json"
    if path.exists():
        if json.loads(path.read_text()) != json.loads(json.dumps(spec)):
            raise RuntimeError("Frozen inputs changed. Keep this archive and choose a new Round 2 directory.")
    else:
        # Only the process holding the root lock calls this.
        tmp = output / ".new-protocol.json"
        experiment.dump(tmp, spec)
        tmp.replace(path)
    return spec


def perform(case, name, cfg, backend, stage):
    from . import harness_v2
    start = time.monotonic()
    utc = datetime.now(timezone.utc).isoformat()
    with tempfile.TemporaryDirectory(prefix="mrb-parent-") as tmp:
        parent = corpus.snapshot(case, Path(tmp) / "parent")
        with sandbox.workspace(parent, source_dirs=[case["src_root"]], python=corpus.python(),
                               public_target=case["public_nodes"]) as ws:
            issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
            args = (ws, issue, cfg["group"], stage / "trajectory.jsonl")
            if cfg["harness"] == "v1":
                summary = harness.run(*args, backend=backend, **cfg["limits"])
            else:
                summary = harness_v2.run(*args, backend=backend, features=cfg["features"], **cfg["limits"])
            changes = ws.changes()
            patch = ws.diff().encode()
        (stage / "submission.patch").write_bytes(patch)
        judge = experiment.verdict(case, parent, changes)
    return {"case": case["id"], "group": cfg["group"], "arm": name, "started_utc": utc,
            "summary": summary, "judge": judge, "elapsed_seconds": time.monotonic()-start,
            "submission_sha256": experiment.digest(patch),
            "trajectory_sha256": experiment.digest((stage / "trajectory.jsonl").read_bytes())}


def run_arm(name, cases, output, spec):
    from .models_v2 import get_backend
    cfg = spec["arms"][name]
    path = output / name
    path.mkdir(exist_ok=True)
    pending = [c for c in cases if not (path / c["id"] / "result.json").is_file()]
    if not pending:
        return 0
    backend = get_backend(cfg["model"])
    backend.verify(download=False)
    backend.decide([{"role": "user", "content": "Say OK."}], 3)
    failures = 0
    for case in pending:
        stage = output / ".attempts" / f"{name}-{case['id']}-{uuid.uuid4().hex}"
        stage.mkdir(parents=True)
        try:
            result = perform(case, name, cfg, backend, stage)
            experiment.dump(stage / "result.json", result)
            summary = result["summary"]
            if summary["turns"] < 2 or summary["status"] in ("model_error", "backend_budget_error"):
                raise RuntimeError("Incomplete backend attempt, see trajectory")
            stage.rename(path / case["id"])
            print(name, case["id"], summary["status"], result["judge"]["resolved"], summary["turns"],
                  summary["tokens"], round(result["elapsed_seconds"], 1), flush=True)
        except Exception:
            failures += 1
            error = traceback.format_exc()
            experiment.dump(stage / "error.json", {"error": error, "case": case["id"], "arm": name})
            print(error, file=sys.stderr, flush=True)
    return failures


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=ROOT / "results/round2")
    p.add_argument("--arm", choices=ARMS)
    p.add_argument("--freeze", action="store_true", help="Record protocol and exit before inference")
    a = p.parse_args()
    output = output_dir(a.out)
    output.mkdir(parents=True, exist_ok=True)
    lockdir = ROOT / ".cache/locks"
    lockdir.mkdir(parents=True, exist_ok=True)
    with (lockdir / experiment.digest(str(output).encode())).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        cases = corpus.cases()
        spec = lock_protocol(output, cases)
        if a.freeze:
            print("Frozen", output / "protocol.json", flush=True)
            return 0
        if a.arm:
            return bool(run_arm(a.arm, cases, output, spec))
    # Isolate model lifetimes. Restarting skips only published attempts.
    failure = False
    for name in ARMS:
        rc = subprocess.run([sys.executable, "-m", "bench.round2", "--out", str(output),
                             "--arm", name], cwd=ROOT).returncode
        failure |= rc != 0
    return int(failure)


if __name__ == "__main__":
    sys.exit(main())
