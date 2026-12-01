"""Read-only test sandboxes, projected solver tools and the post-submission judge."""
from __future__ import annotations

import contextlib
import functools
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time


_CONTROL = {".git", ".hg", ".svn", ".pytest_cache", "__pycache__"}
_MAX_FILE = 1024 * 1024


def _relative(path):
    if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
        raise ValueError("Expected a relative POSIX path")
    parts = path.split("/")
    if any(part in _CONTROL or part in ("", ".", "..") for part in parts):
        raise ValueError("Path is outside the file tool's scope")
    return PurePosixPath(path)


def _targets(root, targets):
    if isinstance(targets, str):
        targets = [targets]
    if not targets or len(targets) > 150:
        raise ValueError("Expected pytest paths or node IDs under tests/")
    for target in targets:
        path = _relative(target.partition("::")[0])
        if path.parts[0] != "tests" or "\x00" in target or not (root / path).exists():
            raise ValueError("Missing or out-of-scope test target")
    return list(targets)


def _check_tree(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("Expected an independent snapshot directory")
    for path in root.rglob("*"):
        if path.is_symlink() or path.name in _CONTROL or not (path.is_file() or path.is_dir()):
            raise ValueError("Snapshot contains a link, control directory, or special file")


@functools.lru_cache(maxsize=8)
def _runtime(binary):
    # Discover only trusted installed interpreter paths, from outside the problem tree.
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    probe = subprocess.check_output(
        [str(binary), "-I", "-c",
         "import json,sys,sysconfig;print(json.dumps([sys.base_prefix,sys.prefix,sysconfig.get_path('stdlib')]))"],
        cwd="/", env=env, timeout=10, text=True)
    base, prefix, stdlib = map(Path, json.loads(probe))
    if prefix in (Path("/"), Path.home()) or base in (Path("/"), Path.home()):
        raise RuntimeError("Python must have a dedicated installation prefix")
    return base.resolve(), prefix.resolve(), stdlib.resolve()


def _mac_profile(root, scratch, binary):
    base, prefix, _ = _runtime(binary)
    resolved = binary.resolve()
    # Darwin framework launchers exec Python.app from within the same base prefix.
    runtime = {base, prefix, resolved}
    read = runtime | {root, scratch}
    metadata = {p for item in read | {binary, resolved} for p in item.parents}
    metadata.update(map(Path, ("/dev", "/tmp", "/var", "/usr/bin")))
    link = binary
    while link.is_symlink():
        link = Path(os.path.normpath(link.parent / os.readlink(link)))
        metadata.update((link, *link.parents))

    def filters(kind, paths):
        return " ".join(f"({kind} {json.dumps(str(p), ensure_ascii=False)})" for p in sorted(paths))

    return f"""
(version 1)
(deny default)
(import "system.sb")
(allow sysctl-read)
(allow file-read-metadata {filters("literal", metadata)})
(allow file-read* {filters("subpath", read)} (literal "/dev/null") (literal "/dev/random") (literal "/dev/urandom"))
(allow file-map-executable {filters("subpath", runtime)})
(allow process-exec (literal {json.dumps(str(resolved), ensure_ascii=False)}) {filters("subpath", [base / "Resources" / "Python.app"])})
(allow file-write* {filters("subpath", [scratch])} (literal "/dev/null"))
(allow signal (target self))
(deny network*)
"""


def _sandbox_command(root, scratch, binary, cmd):
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
        return ["/usr/bin/sandbox-exec", "-p", _mac_profile(root, scratch, binary), *cmd]
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        base, prefix, _ = _runtime(binary)
        paths = {root, base, prefix, *map(Path, ("/usr", "/lib", "/lib64", "/bin"))}
        flags = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                 "--proc", "/proc", "--dev", "/dev"]
        for path in sorted(paths, key=lambda p: (len(p.parts), str(p))):
            if path.exists():
                flags += ["--ro-bind", str(path), str(path)]
        return [*flags, "--bind", str(scratch), str(scratch), "--chdir", str(root), "--", *cmd]
    raise RuntimeError("Sandbox unavailable. Requires macOS sandbox-exec or Linux bubblewrap.")


def test(root, python, targets, timeout=45):
    """Run only whitelisted pytest arguments. No inherited env, shell or host fallback."""
    root = Path(root).resolve()
    binary = Path(python).absolute()
    targets = _targets(root, targets)
    start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="mrb-tmp-") as tmp:
        scratch = Path(tmp).resolve()
        env = {
            "PATH": "/usr/bin:/bin", "HOME": str(scratch), "TMPDIR": str(scratch),
            "PYTHONPATH": os.pathsep.join(map(str, (root / "src", root))),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
            "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONHASHSEED": "0",
            "LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8", "TZ": "UTC",
        }
        cmd = [str(binary), "-m", "pytest", "-c", "/dev/null", "--rootdir=.",
               "-p", "no:cacheprovider", "--tb=short", "-q", "--color=no", *targets]
        cmd = _sandbox_command(root, scratch, binary, cmd)
        # Timeout covers the entire process group, including children waiting on pipes.
        with tempfile.TemporaryFile() as log:
            proc = subprocess.Popen(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    start_new_session=True)
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                code = 124
            size = log.tell()
            log.seek(0)
            output = log.read(65536)
            if size > 65536:
                log.seek(max(65536, size - 65536))
                output += b"\n...[process output clipped]...\n" + log.read()
    output = output.decode("utf-8", "replace").replace(str(root) + "/", "").replace(str(scratch), "<tmp>")
    if code == 124:
        output += "\npytest timed out\n"
    summary = output.strip().splitlines()[-1:] or [""]
    counts = {kind: int(n) for n, kind in re.findall(
        r"\b(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)\b", summary[0])}
    return {"code": code, "output": output, "seconds": round(time.monotonic() - start, 4),
            "counts": counts}


def green(result):
    counts = result["counts"]
    return result["code"] == 0 and counts.get("passed", 0) > 0 and set(counts) == {"passed"}


class Workspace:
    """Bounded text operations on one parent export. Tests only get read access to it."""

    def __init__(self, root, *, source_dirs=("src",), python=sys.executable, public_target="tests"):
        self.root = Path(root).absolute()
        _check_tree(self.root)
        self.root = self.root.resolve()
        self.source_dirs = tuple(str(_relative(path)) for path in source_dirs)
        if any(path.split("/")[0] == "tests" for path in self.source_dirs):
            raise ValueError("Source and test namespaces must be separate")
        self.python = Path(python).absolute()
        self.public_target = _targets(self.root, public_target)
        self._original = {}

    def _path(self, name):
        p = self.root / _relative(name)
        if p.resolve() != p or not p.is_relative_to(self.root):
            raise ValueError("Path must stay inside the snapshot")
        return p

    def files(self):
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")
                      if p.is_file() and not set(p.relative_to(self.root).parts) & _CONTROL)

    def read(self, path):
        p = self._path(path)
        if not p.is_file() or p.stat().st_size > _MAX_FILE:
            raise ValueError("Not a readable text file within 1 MiB")
        return p.read_text(encoding="utf-8")

    def search(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 1024:
            raise ValueError("Expected nonempty search text of at most 1024 characters")
        query = query.casefold()
        lines = []
        for path in self.files():
            try:
                content = self.read(path)
            except (OSError, ValueError):
                continue
            for n, line in enumerate(content.splitlines(), 1):
                if query in line.casefold():
                    lines.append(f"{path}:{n}:{line[:1000]}")
                    if len(lines) >= 1000:
                        return "\n".join(lines + ["[search stopped after 1000 matches]"])
        return "\n".join(lines) or "(no matches)"

    def _source(self, path):
        return path.endswith(".py") and any(path.startswith(d + "/") for d in self.source_dirs)

    def write(self, path, text):
        p = self._path(path)
        custom = re.fullmatch(r"tests/test_agent_[\w-]+\.py", path)
        if not (self._source(path) or (custom and (path in self._original or not p.exists()))):
            raise ValueError("Writes require package source or a new tests/test_agent_*.py")
        if not isinstance(text, str) or len(text.encode()) > _MAX_FILE or "\x00" in text:
            raise ValueError("Expected UTF-8 source text within 1 MiB")
        before = self.read(path) if p.exists() else None
        if before == text:
            raise ValueError("Edit makes no change")
        self._original.setdefault(path, before)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return f"Updated {path}"

    def edit(self, path, old, new):
        current = self.read(path)
        if not old or current.count(old) != 1:
            raise ValueError("Old text must match exactly once")
        return self.write(path, current.replace(old, new, 1))

    def pytest(self, target=None):
        return test(self.root, self.python, self.public_target if target is None else target)

    def changes(self):
        return {p: self.read(p) for p, before in self._original.items()
                if self._source(p) and self.read(p) != before}

    def diff(self):
        changes = self.changes()
        if not changes:
            return ""
        # git --no-index needs no .git and excludes scratch tests, deps and results.
        with tempfile.TemporaryDirectory(prefix="mrb-diff-") as tmp:
            tmp = Path(tmp)
            for side in ("a", "b"):
                (tmp / side).mkdir()
            for path, current in changes.items():
                for side, content in (("a", self._original[path]), ("b", current)):
                    if content is not None:
                        dest = tmp / side / path
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(content, encoding="utf-8")
            cmd = ["git", "diff", "--no-index", "--no-prefix", "--no-ext-diff",
                   "--no-textconv", "--", "a", "b"]
            result = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True,
                                    env=_git_env(tmp), timeout=10)
            if result.returncode not in (0, 1):
                raise RuntimeError("Could not compare workspace edits")
            return result.stdout


def _git_env(root):
    return {"PATH": "/usr/bin:/bin", "HOME": str(root), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CEILING_DIRECTORIES": str(Path(root).parent)}


@contextlib.contextmanager
def workspace(snapshot, **kwargs):
    _check_tree(Path(snapshot))
    with tempfile.TemporaryDirectory(prefix="mrb-work-") as tmp:
        root = Path(tmp) / "repo"
        shutil.copytree(snapshot, root)
        yield Workspace(root, **kwargs)


def judge(snapshot, *, changes, source_dirs, python, public_target, test_patch, hidden_target):
    """Compare candidates in private fresh parent copies; return only after submission."""
    patch = test_patch if isinstance(test_patch, bytes) else Path(test_patch).read_bytes()
    outcomes = {}
    for kind, targets in (("public", public_target), ("hidden", hidden_target)):
        with workspace(snapshot, source_dirs=source_dirs, python=python,
                       public_target=public_target) as ws:
            for path, text in changes.items():
                if not ws._source(path):
                    raise ValueError("Submitted file outside package source")
                ws.write(path, text)
            if kind == "hidden":
                subprocess.run(
                    ["git", "apply", "--whitespace=nowarn", "--include=tests/*", "-"],
                    cwd=ws.root, input=patch, env=_git_env(ws.root), check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            outcomes[kind] = ws.pytest(targets)
    return {**outcomes, "resolved": all(map(green, outcomes.values()))}
