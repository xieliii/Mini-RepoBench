"""Mine released history, export independent parent snapshots, and verify golden pairs."""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor

from . import sandbox

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "corpus"
CACHE = ROOT / ".cache"
PROJECTS = {
    "click": ("934813e4d421071a1b3db3973c02fe2721359a6e", "src/click", 13),
    "jinja": ("dd4a8b5466d8790540c181590b14db4d4d889d57", "src/jinja2", 12),
}
RELEASES = {"click": "8.1.8", "jinja": "3.1.4"}
PUBLIC = {
    "click": ["tests/test_basic.py::" + n for n in (
        "test_basic_functionality", "test_basic_group", "test_int_option",
        "test_choice_option", "test_required_option")] + [
        "tests/test_arguments.py::test_nargs_star", "tests/test_arguments.py::test_file_args",
        "tests/test_arguments.py::test_missing_arg",
        "tests/test_parser.py::test_split_arg_string",
    ],
    "jinja": ["tests/test_filters.py::TestFilter::" + n for n in (
        "test_filter_calling", "test_capitalize", "test_default", "test_batch",
        "test_format", "test_join", "test_length")] + [
        "tests/test_inheritance.py::TestInheritance::test_layout",
        "tests/test_inheritance.py::TestInheritance::test_super",
        "tests/test_lexnparse.py::TestTokenStream::test_iter",
        "tests/test_lexnparse.py::TestLexer::test_comments",
        "tests/test_lexnparse.py::TestParser::test_balancing",
    ],
}
CONTROL = {".git", ".hg", ".svn", ".pytest_cache", "__pycache__"}


def python():
    return CACHE / "venv" / "bin" / "python"


def git(project, *args):
    return subprocess.check_output(["git", "--git-dir", str(CACHE / "repos" / (project + ".git")), *args])


def prepare(offline=False):
    """Fetch once. Subsequent runs can prohibit downloads with --offline."""
    repos = CACHE / "repos"
    repos.mkdir(parents=True, exist_ok=True)
    for project, (anchor, _, _) in PROJECTS.items():
        path = repos / (project + ".git")
        bundle = DATA / "upstream" / (project + ".bundle")
        digests = json.loads((DATA / "upstream" / "sha256.json").read_text())
        if hashlib.sha256(bundle.read_bytes()).hexdigest() != digests[project]:
            raise RuntimeError(f"Upstream bundle checksum mismatch: {project}")
        if not path.exists():
            with tempfile.TemporaryDirectory(dir=repos) as tmp:
                staged = Path(tmp) / "objects.git"
                subprocess.run(["git", "init", "--bare", "--quiet", str(staged)], check=True)
                tag = "refs/tags/" + RELEASES[project]
                subprocess.run(["git", "--git-dir", str(staged), "fetch", str(bundle),
                                f"{tag}:{tag}"], check=True)
                staged.rename(path)
        git(project, "cat-file", "-e", anchor + "^{commit}")
    wheels = CACHE / "wheels"
    wheels.mkdir(exist_ok=True)
    if not python().exists():
        subprocess.run([sys.executable, "-m", "venv", str(python().parents[1])], check=True)
    pip = [str(python()), "-m", "pip", "--disable-pip-version-check"]
    req = ["-r", str(DATA / "requirements.txt")]
    install = [*pip, "install", "--no-index", "--find-links", str(wheels), *req]
    if subprocess.run(install).returncode:
        if offline:
            raise RuntimeError("Missing pinned wheels for this interpreter/platform")
        subprocess.run([*pip, "download", "--only-binary=:all:", "-d", str(wheels), *req], check=True)
        subprocess.run(install, check=True)


def cases():
    return json.loads((DATA / "manifest.json").read_text())["cases"]


def unpack(archive, dest):
    """An agent sees regular parent files only. Never materialize links or Git control state."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if dest.is_symlink() or any(dest.iterdir()):
        raise ValueError("Snapshot destination must be a new or empty directory")
    with tarfile.open(fileobj=archive, mode="r:*") as tar:
        for item in tar:
            name = PurePosixPath(item.name)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError("Non-relative archive entry")
            if not name.parts or CONTROL.intersection(name.parts) or not item.isfile():
                continue
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                shutil.copyfileobj(tar.extractfile(item), f)
            path.chmod(0o755 if item.mode & 0o111 else 0o644)
    return dest


def snapshot(case, dest):
    return unpack(io.BytesIO(git(case["project"], "archive", "--format=tar", case["parent"])), dest)


def changes(project):
    anchor, src_root, _ = PROJECTS[project]
    log = git(project, "log", "--no-merges", "--format=@@%H %s", "--numstat", anchor).decode()
    for entry in log.split("@@")[1:]:
        header, _, delta = entry.partition("\n")
        commit, _, title = header.partition(" ")
        rows = [line.split("\t") for line in delta.splitlines() if line]
        if not 2 <= len(rows) <= 4 or any(len(row) != 3 or not row[0].isdigit() for row in rows):
            continue
        src = [p for _, _, p in rows if p.startswith(src_root + "/") and p.endswith(".py")]
        tests = [p for _, _, p in rows if p.startswith("tests/") and p.endswith(".py")]
        if not src or not tests:
            continue
        if re.search(r"cve-|security|exploit|malicious|injection|sandbox|xmlattr|traversal",
                     title + " " + " ".join(src + tests), re.I):
            continue
        if sum(int(a) + int(b) for a, b, p in rows if p in src) > 50:
            continue
        yield {"commit": commit, "title": title, "source_files": src, "test_files": tests,
               "changed_files": [r[-1] for r in rows]}


def test_nodes(text, diff):
    """Select whole changed pytest functions, including parametrizations and decorators."""
    hunks = []
    for start, count in re.findall(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        first = int(start)
        hunks.append((first, first + max(1, int(count or "1")) - 1))
    nodes = []
    def visit(body, prefix=""):
        for node in body:
            if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                visit(node.body, prefix + node.name + "::")
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                first = min([node.lineno] + [d.lineno for d in node.decorator_list])
                if any(first <= end and start <= node.end_lineno for start, end in hunks):
                    nodes.append(prefix + node.name)
    visit(ast.parse(text).body)
    return nodes


def patches(project, row):
    fix = row["commit"]
    parent = git(project, "rev-parse", fix + "^").decode().strip()
    def diff(paths, *flags):
        return git(project, "diff", "--no-ext-diff", "--no-renames", "--full-index", *flags, parent, fix, "--", *paths)
    nodes = []
    for p in row["test_files"]:
        contents = git(project, "show", fix + ":" + p).decode()
        nodes.extend(p + "::" + n for n in test_nodes(contents, diff([p], "-U0").decode()))
    if not nodes:
        raise ValueError("No changed pytest functions")
    return parent, nodes, diff(row["test_files"]), diff(row["source_files"])


def apply(root, patch):
    # Work trees live outside the benchmark repository. Git must not discover a parent index.
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CEILING_DIRECTORIES": str(root.parent)}
    subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], input=patch, cwd=root,
                   env=env, capture_output=True, check=True)


def failure_nodes(result, selectors):
    # Exit code 1 also covers pytest internal/plugin mishaps. Require failures inside selected tests.
    if result["code"] != 1 or not result["counts"].get("failed") or set(result["counts"]) - {"passed", "failed"}:
        return []
    found = re.findall(r"^FAILED (tests/\S+?)(?: - |$)", result["output"], re.M)
    if len(found) != result["counts"]["failed"] or any(
            not any(n == s or n.startswith(s + "[") for s in selectors) for n in found):
        return []
    return sorted(found)


def verify_case(case, test_patch, src_patch):
    records = []
    failed = []
    for step in ("public_parent", "red", "red", "green", "green", "public_fixed"):
        with tempfile.TemporaryDirectory(prefix="mrb-gold-") as tmp:
            root = snapshot(case, tmp)
            if step in ("red", "green"):
                apply(root, test_patch)
            if step in ("green", "public_fixed"):
                apply(root, src_patch)
            targets = case["public_nodes"] if step.startswith("public") else case["hidden_nodes"]
            result = sandbox.test(root, python(), targets)
        result["output"] = result["output"].replace(str(ROOT), "<benchmark>")
        records.append(dict(phase=step, **result))
        if step == "red":
            nodes = failure_nodes(result, targets)
            ok = bool(nodes) and (not failed or failed == nodes)
            failed = nodes
        else:
            ok = sandbox.green(result)
        if not ok:
            return False, records
    return True, records


def verify_candidate(args):
    project, row, prompt = args
    try:
        parent, nodes, tests, src = patches(project, row)
        case = dict(row, project=project, parent=parent, prompt=prompt, hidden_nodes=nodes,
                    src_root=PROJECTS[project][1], public_nodes=PUBLIC[project],
                    source_sha256=hashlib.sha256(src).hexdigest(), tests_sha256=hashlib.sha256(tests).hexdigest())
        ok, evidence = verify_case(case, tests, src)
        return ok, case, evidence, tests, src
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, SyntaxError) as e:
        return False, row, [{"error": str(e)}], None, None


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def mine(jobs):
    # Preserve the original admission evidence when repeating the mining experiment.
    out = CACHE / "remine" if (DATA / "manifest.json").exists() else DATA
    out.mkdir(parents=True, exist_ok=True)
    briefs = json.loads((DATA / "briefs.json").read_text())
    accepted = []
    rejects = []
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        for project, (_, _, quota) in PROJECTS.items():
            eligible = {r["commit"][:7]: r for r in changes(project)}
            candidates = [(project, eligible[sha], prompt) for sha, prompt in briefs[project].items() if sha in eligible]
            selected = 0
            for ok, case, evidence, test_patch, src_patch in pool.map(verify_candidate, candidates):
                print(project, case["commit"][:7], "ADMIT" if ok else "REJECT", flush=True)
                if not ok:
                    rejects.append(dict(project=project, commit=case["commit"], last=evidence[-1]))
                    continue
                selected += 1
                case["id"] = f"{project}-{selected:02d}"
                case["patch_dir"] = "corpus/cases/" + case["id"]
                path = out / "cases" / case["id"]
                path.mkdir(parents=True, exist_ok=True)
                (path / "tests.patch").write_bytes(test_patch)
                (path / "source.patch").write_bytes(src_patch)
                dump(path / "gold.json", evidence)
                accepted.append(case)
                if selected == quota:
                    break
            if selected != quota:
                dump(CACHE / "rejections.json", rejects)
                raise RuntimeError(f"Admitted {selected}/{quota} {project} candidates, see .cache/rejections.json")
    dump(out / "manifest.json", {"version": 1, "anchors": {k: v[0] for k, v in PROJECTS.items()}, "cases": accepted})
    dump(out / "rejections.json", rejects)
    if out != DATA and accepted != cases():
        raise RuntimeError("Re-mined corpus differs from the locked manifest. Inspect .cache/remine.")


def verify_locked(case):
    try:
        return verify_provenance(case)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError, SyntaxError) as e:
        return case["id"], False, [{"error": str(e)}]


def verify_provenance(case):
    p = ROOT / case["patch_dir"]
    test_patch, src_patch = [(p / name).read_bytes() for name in ("tests.patch", "source.patch")]
    parent, nodes, from_git_test, from_git_src = patches(case["project"], case)
    if (test_patch != from_git_test or src_patch != from_git_src or parent != case["parent"]
        or nodes != case["hidden_nodes"] or hashlib.sha256(test_patch).hexdigest() != case["tests_sha256"]
        or hashlib.sha256(src_patch).hexdigest() != case["source_sha256"]):
        return case["id"], False, [{"error": "Pinned provenance did not match"}]
    ok, logs = verify_case(case, test_patch, src_patch)
    return case["id"], ok, logs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "scan", "mine", "verify"])
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    prepare(args.offline)
    if args.action == "scan":
        for project in PROJECTS:
            for row in changes(project):
                print(json.dumps(dict(project=project, **row)))
    if args.action == "mine":
        mine(args.jobs)
    if args.action == "verify":
        with ThreadPoolExecutor(max_workers=args.jobs) as pool:
            results = list(pool.map(verify_locked, cases()))
        dump(CACHE / "verification.json", results)
        for case_id, ok, _ in results:
            print(case_id, "PASS" if ok else "FAIL")
        return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
