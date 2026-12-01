"""Controlled A/B/C harness. The only channel to a checkout is Workspace."""
from __future__ import annotations

import ast
import collections
import hashlib
import json
import re
import time
from pathlib import Path


TOOLS = """You are fixing a Python bug in a local code snapshot. Read relevant source before editing. Work from the issue and the local files. Reply with one JSON object per turn, without prose. Available commands:
{"tool":"search","query":"short identifier"} finds a literal in code or tests. Search for a short term that might appear in code. On no match, shorten the term or use {"tool":"files","query":"src/"} to list source paths, then read a likely file. The files query can be any path substring.
{"tool":"read","path":"src/package/file.py","start":1,"lines":45} reads numbered source lines. The number and separator are not file content.
{"tool":"edit","path":"src/package/file.py","old":"exact unique fragment","new":"replacement"} changes one exact occurrence. Use actual whitespace and JSON escapes for newlines. A small fragment is sufficient.
{"tool":"write","path":"tests/test_agent_repro.py","text":"..."} writes a self-test.
{"tool":"test","target":"tests/test_something.py"} runs an existing pytest file or node. Omit target for the public smoke test.
{"tool":"finish"} submits your current source changes. Inspect the relevant implementation, attempt a repair, then finish. Existing tests are read-only. Do not look up upstream fixes."""
MAP_TOOLS = '\n{"tool":"map","query":"symbols or concepts"} searches a local AST index (definitions and line ranges).'
GATE_INSTRUCTIONS = "\nFinishing requires a nonempty focused source diff, a passing public smoke test and your review of the resulting diff. Use finish again after reviewing."
HEADER = "This is the reported behavior to fix:\n"
STOPWORDS = set("about above after allows an and are as at be been by can do does during fix fixes for from handle in into is it its of on or should support that the their this to use using was when which with".split())


def terms(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return set(re.findall(r"[a-z0-9]+", text.lower())).difference(STOPWORDS)


class RepoMap:
    """Index modules and qualified definition names in the visible parent only."""

    def __init__(self, workspace):
        self.entries = []
        prefixes = tuple(str(p).strip("/") + "/" for p in getattr(workspace, "source_dirs", ("src",)))
        for path in sorted(workspace.files()):
            if not path.endswith(".py") or not path.startswith(prefixes):
                continue
            try:
                tree = ast.parse(workspace.read(path))
            except (SyntaxError, ValueError, UnicodeError):
                continue
            self.entries.append((path, "<module>", 1, 1, terms(path)))
            self.add_definitions(path, tree.body, "")

    def add_definitions(self, path, body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + node.name
                self.entries.append((path, name, node.lineno, node.end_lineno or node.lineno, terms(name)))
                if isinstance(node, ast.ClassDef):
                    self.add_definitions(path, node.body, name + ".")

    def search(self, query, limit=15):
        query_terms = terms(query)
        ranked = []
        for path, name, first, last, tokens in self.entries:
            name_score = len(tokens & query_terms)
            path_score = len(terms(path) & query_terms)
            if not (name_score or path_score):
                continue
            score = 3 * name_score + path_score
            ranked.append((-score, path, first, name, last))
        if not ranked:
            modules = [r[0] for r in self.entries if r[1] == "<module>"]
            return "Modules: " + ", ".join(modules[:limit])
        return "\n".join(f"{path}:{start}-{end} {name}" for _, path, start, name, end in sorted(ranked)[:limit])


def clipped(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit] + "\n[output truncated]"


def condensed(text, tool, limit):
    """Keep search hits across files and pytest failures/frames within the common cap."""
    if len(text) <= limit:
        return text
    lines = text.splitlines()
    if tool == "search":
        by_file = collections.defaultdict(list)
        for line in lines:
            by_file[line.partition(":")[0]].append(line)
        selected = []
        for index in range(max(map(len, by_file.values()), default=0)):
            for hits in by_file.values():
                if index < len(hits):
                    selected.append(hits[index])
            if sum(len(line) + 1 for line in selected) >= limit:
                break
        body = "\n".join(selected)
        return clipped(f"[{len(lines)} matching lines across {len(by_file)} files]\n" + body, limit)
    if tool == "test":
        frame = re.compile(r"^(?:E\s|FAILED\b|ERROR\b|[\w./-]+\.py:\d+|_{2,}[^_])")
        focus = list(dict.fromkeys(line for line in lines[:-1] if frame.search(line.lstrip())))
        summary = lines[-1][-min(500, limit // 3):]
        return clipped("\n".join(focus), limit - len(summary) - 40) + "\n[pytest summary]\n" + summary
    return clipped(text, limit)


def parse_action(raw):
    stripped = raw.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        stripped = stripped.split("\n", 1)[-1][:-3].strip()
    action = json.loads(stripped)
    if not isinstance(action, dict) or not isinstance(action.get("tool"), str):
        raise ValueError("Provide one JSON object containing a tool name.")
    return action


def field(action, name, default=None):
    value = action.get(name, default)
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string.")
    return value


def inspect_diff(diff):
    """Report patch size and reject added trailing whitespace without penalizing blank lines."""
    added = [s[1:] for s in diff.splitlines() if s.startswith("+") and not s.startswith("+++ ")]
    removed = sum(s.startswith("-") and not s.startswith("--- ") for s in diff.splitlines())
    return {"added": len(added), "removed": removed, "hunks": sum(s.startswith("@@ ") for s in diff.splitlines()),
            "trailing_whitespace": sum(s.endswith((" ", "\t")) for s in added)}


class Tools:
    def __init__(self, workspace, issue, group):
        self.workspace = workspace
        self.issue = issue
        self.group = group
        self.index = RepoMap(workspace) if group != "A" else None
        self.inspected = False
        self.approved_digest = None
        self.last_failure = None
        self.last_invalid_edit = False

    def initial_messages(self):
        system = TOOLS
        user = HEADER + self.issue
        if self.index is not None:
            system += MAP_TOOLS
            user += "\n\nRelevant AST definitions (ranked by words in the issue):\n" + self.index.search(self.issue)
        if self.group == "C":
            system += GATE_INSTRUCTIONS
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def dispatch(self, action, meta):
        from .sandbox import green

        status, failure, ok = "continue", None, True
        tool = action["tool"]
        if not self.inspected and tool not in ("read", "search", "files", "map"):
            raise ValueError("Inspect the local snapshot before editing or submitting.")
        if tool == "files":
            query = field(action, "query", "").casefold()
            paths = [p for p in sorted(self.workspace.files()) if query in p.casefold()]
            observation = "\n".join(paths) or "No paths matched."
        elif tool == "map" and self.index is not None:
            observation = self.index.search(field(action, "query", self.issue))
        elif tool == "search":
            query = field(action, "query")
            if not query.strip():
                raise ValueError("Search for a nonempty literal.")
            observation = self.workspace.search(query) or "No matches."
        elif tool == "read":
            path = field(action, "path")
            start = int(action.get("start", 1))
            size = max(1, min(int(action.get("lines", 45)), 100))
            if start < 1:
                raise ValueError("start is a 1-based line number.")
            lines = self.workspace.read(path).splitlines()
            if start > max(len(lines), 1):
                raise ValueError(f"File has {len(lines)} lines.")
            observation = "\n".join(f"{i + 1}|{lines[i]}" for i in range(start - 1, min(len(lines), start + size - 1)))
            meta["read_range"] = [start, min(len(lines), start + size - 1)]
        elif tool in ("edit", "write"):
            path = field(action, "path")
            if tool == "edit":
                old, new = field(action, "old"), field(action, "new")
                if old == new or not old:
                    raise ValueError("No effective edit. Use a nonempty old fragment and a different new fragment.")
                observation = self.workspace.edit(path, old, new)
            else:
                new = field(action, "text")
                if not re.fullmatch(r"tests/test_agent_\w+\.py", path):
                    raise ValueError("Write is for a new tests/test_agent_*.py self-test. Use edit for source.")
                if path in self.workspace.files() and self.workspace.read(path) == new:
                    raise ValueError("No effective edit. The file already contains that text.")
                observation = self.workspace.write(path, new)
            observation = str(observation or f"Updated {path}.")
            self.approved_digest = None
        elif tool == "test":
            result = self.workspace.pytest(action.get("target"))
            meta["test"] = {"code": result["code"], "target": action.get("target"), "seconds": result["seconds"]}
            observation = f'pytest exit {result["code"]}\n{result["output"]}'
            ok = result["code"] == 0
            if not ok:
                failure = ("test", str(action.get("target")), _test_signature(result["output"]))
        elif tool == "finish":
            if self.group != "C":
                observation, status = "Submitted.", "submitted"
            else:
                diff = self.workspace.diff()
                digest = hashlib.sha256(diff.encode()).hexdigest()
                if diff and digest == self.approved_digest:
                    observation, status = "Reviewed and submitted.", "submitted"
                else:
                    stats = inspect_diff(diff)
                    test = self.workspace.pytest()
                    passed = bool(diff.strip()) and stats["trailing_whitespace"] == 0 and green(test)
                    meta["gate"] = {**stats, "passed": passed, "diff": diff, **test}
                    ok = passed
                    if passed:
                        self.approved_digest = digest
                    else:
                        failure = ("gate", digest, test["code"])
                    verdict = "Review scope and call finish again if every hunk is needed." if passed else "Gate blocked: a nonempty source diff, clean added whitespace and a passing public smoke test are required."
                    observation = (f"{verdict}\nDiff +{stats['added']}/-{stats['removed']}, {stats['hunks']} hunks, "
                                   f"{stats['trailing_whitespace']} trailing-whitespace lines.\n" +
                                   clipped(diff, 1900) + f"\nSmoke exit {test['code']}\n" +
                                   condensed(test["output"], "test", 700))
        else:
            raise ValueError("Unknown tool. Use the commands in the system message.")

        if tool in ("read", "search", "files", "map"):
            self.inspected = True
        return observation, status, failure, ok

    def step(self, raw):
        action = {}
        meta = {"reflection": False}
        try:
            action = parse_action(raw)
            observation, status, failure, ok = self.dispatch(action, meta)
        except (KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
            observation = f"Tool error ({type(error).__name__}): {error}"
            failure = (action.get("tool", "parse"), observation)
            status, ok = "continue", False
        tool = action.get("tool", "")
        if failure is None and tool in ("files", "map", "read", "search"):
            failure = (tool, json.dumps(action, sort_keys=True), hashlib.sha256(observation.encode()).hexdigest())
        meta["raw_observation_chars"] = len(observation)
        observation = clipped(observation, 3000) if self.group == "A" else condensed(observation, tool, 3000)
        invalid_edit = tool in ("edit", "write") and not ok
        repeated_failure = failure is not None and self.last_failure == failure
        if self.group == "C" and (repeated_failure or (invalid_edit and self.last_invalid_edit)):
            observation += "\nRepeated the same outcome. Reconsider the assumption, inspect a different call site or try a smaller edit."
            meta["reflection"] = True
        self.last_failure = failure
        self.last_invalid_edit = invalid_edit
        return action, observation, ok, meta, status


def run(workspace, issue: str, group: str, trace: Path, *, max_steps=14, token_budget=64000, max_output=640, backend=None):
    """Execute and log one attempt using the same cumulative token ledger in all groups."""
    if group not in ("A", "B", "C") or min(max_steps, token_budget, max_output) <= 0:
        raise ValueError("Unknown group or non-positive budget")
    if backend is None:
        from . import model as backend
    started = time.monotonic()
    tools = Tools(workspace, issue, group)
    messages = tools.initial_messages()
    messages[0]["content"] += f" You have at most {max_steps} actions. Each JSON reply uses one action."
    limits = {"max_steps": max_steps, "token_budget": token_budget, "max_output": max_output}
    summary = dict(turns=0, input_tokens=0, output_tokens=0, reflection_count=0, gate_checks=0)
    status = "step_limit"
    trace = Path(trace)
    trace.parent.mkdir(parents=True, exist_ok=True)
    with trace.open("x", encoding="utf-8") as log:
        def record(event):
            log.write(json.dumps(event, ensure_ascii=False) + "\n")
            log.flush()

        record({"event": "init", "version": 1, "group": group, "messages": messages, "limits": limits})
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
                action, observation, ok, meta, outcome = tools.step(raw)
                if outcome == "submitted":
                    status = outcome
            observation += f"\n[{max_steps - step} actions remaining]"
            meta.update(output_cap=cap, counted_input=predicted, changed_paths=sorted(workspace.changes()))
            summary["reflection_count"] += int(meta["reflection"])
            summary["gate_checks"] += int("gate" in meta)
            record({"event": "turn", "step": step, "assistant": raw, "action": action, "observation": observation,
                    "ok": ok, "meta": meta, "input_tokens": input_used, "output_tokens": output_used,
                    "seconds": round(time.monotonic() - then, 4)})
            messages += [{"role": "assistant", "content": raw}, {"role": "user", "content": observation}]
            if status in ("submitted", "backend_budget_error"):
                break
        summary.update(status=status, tokens=summary["input_tokens"] + summary["output_tokens"],
                       seconds=round(time.monotonic() - started, 4), changed_paths=sorted(workspace.changes()))
        record({"event": "finish", **summary})
    return summary


def _test_signature(text):
    # Elapsed times, temporary paths and progress percentages vary between identical failures.
    salient = [s for s in text.splitlines() if s.lstrip().startswith(("FAILED ", "ERROR ", "E "))]
    return re.sub(r"\d+(?:\.\d+)?s\b", "<time>", "\n".join(salient or text.splitlines()[-3:]))
