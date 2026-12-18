"""Round 3 adds a frozen, agent-authored behavioral regression to the V2-C gate."""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
import time

from . import harness as v1
from . import harness_v2 as v2
from . import sandbox

TEST_PATH = "tests/test_agent_repro.py"
WRITE_HINT = ('Use {"tool":"write","path":"tests/test_agent_repro.py","text":"..."} '
              "to write the full pytest module. Import the actual package, call its API with an "
              "example from the issue and assert the expected observable result.")
RULES = ("REQUIRED TEST-FIRST WORKFLOW. Before any source change, reproduce the reported bug. "
         + WRITE_HINT + " Read a nearby public test if the API is unfamiliar. "
         "Writing the test automatically runs it twice on the untouched parent. "
         "If it passes, fails to collect, or tests a mistaken API, correct the test. "
         "A stable behavioral failure freezes that test and enables package edits. "
         "Then make a focused source fix. Every source edit runs public smoke tests and the "
         "unchanged regression. Submit with finish once both are green.")


def _draft_problem(text, packages):
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError) as error:
        return f"Authored test syntax error: {error}"
    imports = set()
    loaded_names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.asname or a.name.split(".")[0] for a in node.names
                           if a.name.split(".")[0] in packages)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if node.module.split(".")[0] in packages:
                imports.update(a.asname or a.name for a in node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            loaded_names.add(node.id)
        elif isinstance(node, ast.Assert):
            if not any(isinstance(e, (ast.Name, ast.Attribute, ast.Call)) for e in ast.walk(node.test)):
                return "Replace a literal-only assertion with an assertion on the package behavior."
    if not imports.intersection(loaded_names):
        return "Explicitly import a name from the target package and use it to exercise its public behavior."
    return ""


def _failures(result, source_dirs):
    """Require pytest call-phase failures with behavioral evidence for every failed node."""
    counts = result["counts"]
    if result["code"] != 1 or not counts.get("failed") or set(counts) - {"passed", "failed"}:
        return []
    output = result["output"]
    nodes = [line[7:].partition(" - ")[0] for line in output.splitlines() if line.startswith("FAILED ")]
    body = re.split(r"(?m)^=+ short test summary info =+$", output)[0]
    headers = re.split(r"(?m)^_{2,} [^\n]+? _{2,}\s*$", body)[1:]
    if (len(nodes) > 150 or len(nodes) != counts["failed"] or len(headers) != len(nodes) or len(set(nodes)) != len(nodes)
            or any(not n.startswith(TEST_PATH + "::") for n in nodes)):
        return []
    signatures = []
    prefixes = tuple(d + "/" for d in source_dirs)
    for node, block in zip(nodes, headers):
        frames = re.findall(r"(?m)^([^\n]+?\.py):(\d+): in ([^\n]+)$", block)
        if not frames or not any(f == TEST_PATH and func.startswith("test_") for f, _, func in frames):
            return []
        errors = re.findall(r"(?m)^E\s+(\S[^\n]*)", block)
        if not errors:
            return []
        first = errors[0]
        path, line, _ = frames[-1]
        if first.startswith(("assert ", "AssertionError", "Failed: DID NOT RAISE")):
            if path != TEST_PATH and not path.startswith(prefixes):
                return []
            kind = "did_not_raise" if first.startswith("Failed:") else "assertion"
        else:
            name = first.partition(":")[0]
            if (not re.fullmatch(r"(?:\w+\.)*\w+", name)
                    or name.rsplit(".", 1)[-1] in {"ImportError", "ModuleNotFoundError"}
                    or not any(f.startswith(prefixes) for f, _, _ in frames)):
                return []
            kind = name
        signatures.append([node, kind, path, int(line)])
    return sorted(signatures)


def _digest(data):
    return hashlib.sha256(data).hexdigest()


class Tools(v2.Tools):
    def __init__(self, workspace, issue, group="C", max_steps=24, features=None):
        if group != "C" or features is not None:
            raise ValueError("The Round 3 comparison uses full V2-C")
        super().__init__(workspace, issue, group, max_steps, features)
        if TEST_PATH in workspace.files():
            raise ValueError("Regression path already exists on this parent")
        self.packages = set()
        for directory in workspace.source_dirs:
            root = workspace._path(directory)
            if (root / "__init__.py").is_file():
                self.packages.add(root.name)
            else:
                self.packages.update(p.stem for p in root.iterdir() if p.is_dir() or p.suffix == ".py")
        self.last_draft = None
        self.red = None
        self.first_write_step = self.red_step = self.first_edit_step = self.first_green_step = None
        self.green = False
        self.green_cache = {}

    def initial_messages(self):
        messages = super().initial_messages()
        messages[0]["content"] = RULES + "\n\n" + messages[0]["content"]
        return messages

    def behavior(self):
        return {"path": TEST_PATH, "test_sha256": self.last_draft, "red": self.red is not None,
                "red_nodes": self.red["nodes"] if self.red else [], "red_total": self.red["total"] if self.red else 0,
                "green": self.green, "first_write_step": self.first_write_step, "red_step": self.red_step,
                "first_edit_step": self.first_edit_step, "first_green_step": self.first_green_step}

    def _parent_test(self):
        ws = self.workspace
        with sandbox.workspace(ws.root, source_dirs=ws.source_dirs, public_target=ws.public_target,
                               python=ws.python) as fresh:
            return fresh.pytest(TEST_PATH)

    def _check_red(self, meta):
        ws = self.workspace
        if ws.changes():
            raise RuntimeError("Parent red cannot be established after source changes")
        self.last_draft = _digest(ws._path(TEST_PATH).read_bytes())
        reason = _draft_problem(ws.read(TEST_PATH), self.packages)
        record = {"sha256": self.last_draft, "accepted": False, "reason": reason, "nodes": [],
                  "signatures": [], "total": 0, "runs": []}
        if not reason:
            first = self._parent_test()
            record["runs"].append(first)
            signatures = _failures(first, ws.source_dirs)
            if signatures:
                second = self._parent_test()
                record["runs"].append(second)
                if signatures == _failures(second, ws.source_dirs) and first["counts"] == second["counts"]:
                    record.update(accepted=True, reason="stable_behavior_failure", signatures=signatures,
                                  nodes=[s[0] for s in signatures], total=sum(first["counts"].values()))
                    self.red = record
                else:
                    record["reason"] = "The second parent run did not repeat the same failure."
            elif sandbox.green(first):
                record["reason"] = "Parent already passes. Reproduce the specific reported behavior."
            else:
                record["reason"] = ("Need a failing test-body assertion or an exception in package behavior. "
                                    "Fix setup, imports, invalid API calls or skipped tests.")
        meta["behavior_red"] = record
        output = v1.condensed(record["runs"][-1]["output"], "test", 1400) if record["runs"] else ""
        if record["accepted"]:
            return ("RED confirmed twice on unmodified parent. Regression is frozen. "
                    "Fix package source, then verify the same test.\n" + output, "continue", None, True)
        return ("RED not established. " + record["reason"] + "\n" + output, "continue",
                ("red", record["reason"]), False)

    def dispatch(self, action, meta):
        tool = action["tool"]
        if tool in ("write", "edit"):
            path = v1.field(action, "path")
            if path == TEST_PATH:
                if self.red:
                    raise ValueError("Regression is frozen after stable RED. Repair package source.")
                if tool == "write":
                    self.workspace.write(path, v1.field(action, "text"))
                else:
                    v2.edit(self.workspace, action, meta)
                return self._check_red(meta)
            if not self.workspace._source(path):
                raise ValueError("Use the single regression path " + TEST_PATH)
            if not self.red:
                raise ValueError("Source edit blocked until stable RED. " + WRITE_HINT)
        if tool == "finish" and not self.red:
            raise ValueError("Finish blocked until stable RED. " + WRITE_HINT)
        return super().dispatch(action, meta)

    def _check_green(self, public):
        record = {"sha256": self.last_draft, "accepted": False, "reason": "awaiting_stable_red",
                  "nodes": self.red["nodes"] if self.red else [], "runs": [], "cached": False}
        if not self.red or not public["diff"]:
            if self.red:
                record["reason"] = "awaiting_source_change"
            return record
        if _digest(self.workspace._path(TEST_PATH).read_bytes()) != self.red["sha256"]:
            raise RuntimeError("Frozen regression bytes changed")
        key = (self.red["sha256"], public["digest"])
        if key in self.green_cache:
            return {**self.green_cache[key], "cached": True}
        full = self.workspace.pytest(TEST_PATH)
        record["runs"].append(full)
        if sandbox.green(full) and full["counts"]["passed"] == self.red["total"]:
            named = self.workspace.pytest(self.red["nodes"])
            record["runs"].append(named)
            if sandbox.green(named) and named["counts"]["passed"] == len(self.red["nodes"]):
                record.update(accepted=True, reason="frozen_regression_green")
        if not record["accepted"]:
            record["reason"] = "Frozen regression needs every test and formerly failing node to pass."
        self.green_cache[key] = record
        return record

    def gate(self, reasons):
        public = super().gate(reasons)
        check = self._check_green(public)
        self.green = check["accepted"]
        return {**public, "public_passed": public["passed"], "behavior_green": check,
                "passed": public["passed"] and self.green}

    def step(self, raw, step, remaining):
        action, obs, ok, meta, status = super().step(raw, step, remaining)
        if "behavior_red" in meta:
            if self.first_write_step is None:
                self.first_write_step = step
            if self.red and self.red_step is None:
                self.red_step = step
        if meta["source_edited"] and self.first_edit_step is None:
            self.first_edit_step = step
        if "gate" in meta:
            check = meta["gate"]["behavior_green"]
            feedback = ("Frozen regression: " + check["reason"])
            if check["runs"] and not check["accepted"]:
                feedback += "\n" + v1.condensed(check["runs"][-1]["output"], "test", 900)
            if self.green and self.first_green_step is None:
                self.first_green_step = step
            base, suffix = obs.rsplit("\n", 1)
            obs = v1.clipped(base, 3500 - len(feedback)) + "\n" + feedback + "\n" + suffix
        return action, obs, ok, meta, status


def run(workspace, issue: str, group: str, trace: Path, *, max_steps=24, token_budget=96000, max_output=640, backend=None, features=None):
    """Use the frozen V2 token ledger with the test-first tools and trial certificate."""
    if group != "C" or min(max_steps, token_budget, max_output) <= 0:
        raise ValueError("Unknown group or non-positive budget")
    if backend is None:
        from .models_v2 import get_backend
        backend = get_backend("coder")
    started = time.monotonic()
    tools = Tools(workspace, issue, group, max_steps, features)
    messages = tools.initial_messages()
    limits = {"max_steps": max_steps, "token_budget": token_budget, "max_output": max_output}
    summary = dict(turns=0, input_tokens=0, output_tokens=0, reflection_count=0, gate_checks=0)
    status = "step_limit"
    trace = Path(trace)
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("x", encoding="utf-8") as log:
        def record(event):
            log.write(json.dumps(event, ensure_ascii=False) + "\n")
            log.flush()

        record({"event": "init", "version": 3, "group": group, "features": features, "messages": messages, "limits": limits})
        for step in range(1, max_steps + 1):
            then = time.monotonic()
            try:
                remaining = token_budget - summary["input_tokens"] - summary["output_tokens"]
                predicted = backend.count(messages)
                cap = min(max_output, remaining - predicted)
                if cap < 1:
                    status = "token_limit"
                    break
                result = backend.decide(messages, max_tokens=cap)
                raw = result["text"]
                input_used, output_used = result["input_tokens"], result["output_tokens"]
                if not isinstance(raw, str) or not all(isinstance(n, int) and n >= 0 for n in (input_used, output_used)):
                    raise ValueError("Invalid response or token counts from backend")
            except Exception as error:
                status = "model_error"
                record({"event": "error", "step": step, "type": type(error).__name__, "message": str(error)})
                break
            summary["turns"] += 1
            summary["input_tokens"] += input_used
            summary["output_tokens"] += output_used
            if input_used + output_used > remaining or output_used > cap:
                # Adapter must count with its own chat template before issuing inference.
                status = "backend_budget_error"
                action, ok, meta = {}, False, {"reflection": False}
                observation = "Backend exceeded the reserved token budget."
            else:
                action, observation, ok, meta, outcome = tools.step(raw, step, max_steps-step)
                if outcome == "submitted":
                    status = outcome
            meta.update(output_cap=cap, counted_input=predicted, changed_paths=sorted(workspace.changes()))
            summary["reflection_count"] += int(meta["reflection"])
            summary["gate_checks"] += int("gate" in meta)
            record({"event": "turn", "step": step, "assistant": raw, "action": action, "observation": observation,
                    "ok": ok, "meta": meta, "input_tokens": input_used, "output_tokens": output_used,
                    "seconds": round(time.monotonic() - then, 4)})
            messages += [{"role": "assistant", "content": raw}, {"role": "user", "content": observation}]
            if status in ("submitted", "backend_budget_error"):
                break
        summary.update(behavior=tools.behavior(), status=status, tokens=summary["input_tokens"] + summary["output_tokens"],
                       seconds=round(time.monotonic() - started, 4), changed_paths=sorted(workspace.changes()))
        record({"event": "finish", **summary})
    return summary
