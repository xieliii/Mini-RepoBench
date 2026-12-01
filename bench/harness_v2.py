"""Second-round harness. Its only view of a problem is the public Workspace projection."""
from __future__ import annotations

import ast
from bisect import bisect_right
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time

from . import harness as v1
from . import sandbox

LIMITS = {"max_steps": 24, "token_budget": 96000, "max_output": 640}
BASE = """Fix the reported Python behavior by editing package code. Start with a read or search of actual source. If you see a likely location in the index, read those lines first. Choose one JSON tool call per turn, no explanation or markdown.
{"tool":"search","query":"short identifier","scope":"source"} literal search; scope is source (default), tests, or all.
{"tool":"files","query":"path substring"} lists matching paths.
{"tool":"read","path":"src/pkg/file.py","start":20,"lines":50} returns numbered lines. Read around the logic before changing it.
{"tool":"edit","path":"src/pkg/file.py","start_line":23,"end_line":24,"new":"    complete replacement lines"} replaces inclusive line numbers. Preserve Python indentation. A line number and | are display labels.
{"tool":"edit","path":"src/pkg/file.py","old":"existing substring","new":"replacement"} replaces a unique fragment; optional start_line/end_line restrict the match. Use JSON newline escapes inside strings.
{"tool":"write","path":"tests/test_agent_repro.py","text":"..."} writes a self-test. {"tool":"test","target":"tests/test_agent_repro.py"} runs one public test file or node. Omit target to run fixed smoke tests.
{"tool":"finish"} submits current source. Check that your change handles the issue's actual example and preserves existing cases."""
EDIT_HINT = "\nYou may also replace whole lines with an edit containing path, start_line, end_line and new. Preserve indentation. Start/end are inclusive, and can also restrict an old fragment."
MAP_HINT = '\n{"tool":"map","query":"concept or API"} ranks methods and reports line numbers for related conditions, attributes and expressions.'
GATE_HINT = "\nEach source edit is checked for syntax and with the public smoke tests. Before the last two actions we check the diff again. Fix any diagnostics. One finish submits a nonempty clean diff with a passing smoke test."
SYMBOL = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
KEYWORDS = set("self cls src project package source python str return if else elif none def and or not in is pass for by should must issue".split())


def words(text):
    return v1.terms(text) - KEYWORDS


def source_files(ws):
    prefix = tuple(p + "/" for p in ws.source_dirs)
    return [p for p in ws.files() if p.startswith(prefix) and p.endswith(".py")]


def lf_lines(text, keepends=False):
    if not text:
        return []
    chunks = text.split("\n")
    rows = [(ln + "\n" if keepends else ln) for ln in chunks[:-1]]
    if chunks[-1]:
        rows.append(chunks[-1])
    return rows


def levenshtein_scores(needle, candidates):
    """Myers bit-vector recurrence for exact Levenshtein distance to one fixed needle."""
    masks = defaultdict(int)
    for i, char in enumerate(needle):
        masks[char] |= 1 << i
    for candidate in candidates:
        if not needle:
            yield len(candidate)
            continue
        distance = len(needle)
        highest = 1 << (distance - 1)
        positive = (1 << distance) - 1
        negative = 0
        for char in candidate:
            match = masks.get(char, 0)
            columns = match | negative
            horizontal = (((match & positive) + positive) ^ positive) | match
            up = negative | ~(horizontal | positive)
            down = positive & horizontal
            distance += bool(up & highest) - bool(down & highest)
            up = (up << 1) | 1
            down <<= 1
            positive = down | ~(columns | up)
            negative = up & columns
        yield distance


def edit_bound(action, key, default):
    alias = key + "_line"
    if key in action and alias in action and int(action[key]) != int(action[alias]):
        raise ValueError(f"Conflicting values for {key} and {alias}.")
    return int(action.get(alias, action.get(key, default)))


class SourceMap:
    """AST locations retain the parent method and a concrete line inside its implementation."""

    def __init__(self, ws):
        self.ws = ws
        self.by_path = {}
        for path in source_files(ws):
            self.update(path)

    def update(self, path):
        rows = []
        self.by_path[path] = rows
        text = self.ws.read(path)
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return
        lines = lf_lines(text)

        def visit(node, owner="", definition=None):
            if isinstance(node, SYMBOL):
                owner = ".".join(filter(None, (owner, node.name)))
                definition = (owner, node.lineno, node.end_lineno)
                doc = (ast.get_docstring(node, clean=False) or "").split("\n\n")[0]
                rows.append((definition, node.lineno, "definition", words(node.name), words(doc[:200])))
            elif definition and isinstance(node, (ast.If, ast.IfExp, ast.While, ast.Return, ast.Assign,
                                                   ast.AnnAssign, ast.For, ast.Attribute, ast.ExceptHandler)):
                line = node.lineno
                expression = lines[line - 1].strip()
                rows.append((definition, line, expression[:150], words(expression), set()))
            for child in ast.iter_child_nodes(node):
                visit(child, owner, definition)
        visit(tree)
        # An attribute and its surrounding condition often point at the same physical line.
        seen = set()
        unique = []
        for row in rows:
            loc = row[0], row[1]
            if loc not in seen:
                unique.append(row)
                seen.add(loc)
        self.by_path[path] = unique

    def search(self, query, limit=9):
        query = words(query)
        rows = [(p, *r) for p, rr in self.by_path.items() for r in rr]
        counts = Counter(t for _, _, _, _, text, doc in rows for t in query & (text | doc))
        idf = {t: math.log1p(len(rows) / (1 + counts[t])) for t in query}
        ranked = []
        for path, definition, n, display, tokens, doc in rows:
            name, start, end = definition
            local = sum(idf[t] for t in sorted(query & tokens))
            signature = sum(idf[t] for t in sorted(query & words(name)))
            description = sum(idf[t] for t in sorted(query & doc))
            score = local + 0.18 * signature + 0.33 * description
            if score > 0:
                ranked.append((-score, path, n, start, end, name, display))
        hits = []
        per_method = Counter()
        for _, path, n, start, end, name, display in sorted(ranked):
            key = (path, start)
            if per_method[key] >= 2:
                continue
            per_method[key] += 1
            hits.append(f"{path}:{n} {name} [{start}-{end}] {display}")
            if len(hits) == limit:
                break
        return "\n".join(hits) or "Modules: " + ", ".join(sorted(self.by_path)[:limit])


def line_ranges(numbers):
    spans = []
    for n in sorted(set(numbers)):
        if spans and n == spans[-1][1] + 1:
            spans[-1][1] = n
        else:
            spans.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in spans) or "none"


def positions(text, fragment):
    if not fragment:
        return []
    hits = []
    pos = text.find(fragment)
    while pos >= 0:
        hits.append(pos)
        pos = text.find(fragment, pos + 1)
    return hits


def edit(ws, action, meta):
    path = v1.field(action, "path")
    src = ws.read(path)
    lines = lf_lines(src, keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    new = v1.field(action, "new")
    scoped = any(k in action for k in ("start_line", "end_line", "start", "end"))
    start = edit_bound(action, "start", 1)
    end = edit_bound(action, "end", start if scoped else len(lines))
    if not 1 <= start <= end <= len(lines):
        raise ValueError(f"Invalid inclusive line range {start}-{end}; file has {len(lines)} lines.")
    a, b = offsets[start-1], offsets[end]
    if "old" in action:
        old = v1.field(action, "old")
        if not old:
            raise ValueError("Old fragment is empty. For whole lines omit old and supply start/end.")
        hits = positions(src, old)
        hit_lines = [bisect_right(offsets, n) for n in hits]
        local = [n for n in hits if a <= n and n + len(old) <= b]
        if len(local) != 1:
            decoded = old.replace("\\n", "\n").replace("\\t", "\t").replace('\\"', '"')
            pieces = lf_lines(decoded)
            needle = max((re.sub(r"^\s*\d+\|", "", ln).strip() for ln in pieces), key=len, default="")
            anchors = sorted(set(hit_lines), key=lambda n: (abs(n-start), n))[:3] if hit_lines else []
            if not anchors:
                # Score the longest nonempty requested line against each trimmed source line.
                # Context windows and reported line numbers always come from the unmodified text.
                candidates = [ln.strip() for ln in lines]
                ranks = []
                for n, dist in enumerate(levenshtein_scores(needle, candidates), 1):
                    if candidates[n-1]:
                        ratio = dist / max(len(needle), len(candidates[n-1]), 1)
                        ranks.append((ratio, dist, abs(n-start) if scoped else 0, n))
                anchors = [n for _, _, _, n in sorted(ranks)[:3]]
            meta["edit_diagnostic"] = {"type": "ambiguous" if len(local)>1 else "no_match_in_range", "all_hit_lines": sorted(set(hit_lines)), "match_count": len(hits),
                                       "range": [start, end], "anchors": anchors,
                                       "distance_metric": "normalized Levenshtein, longest trimmed requested line"}
            preview = []
            for n in sorted({i for n in anchors for i in range(max(1,n-1), min(len(lines),n+1)+1)}):
                line = lines[n-1].rstrip(chr(10))
                preview.append(f"{n}|{line}")
                if n in anchors:
                    preview.append("    exact line JSON: " + json.dumps(line, ensure_ascii=False))
            raise ValueError(f"{len(local)} matches in requested range; exact hit lines in entire file: {line_ranges(hit_lines)}. "
                             "Choose a numbered range to replace whole lines. Current nearby text (indentation preserved):\n" +
                             "\n".join(preview))
        a, b = local[0], local[0] + len(old)
    elif scoped:
        if new and not new.endswith("\n") and src[a:b].endswith("\n"):
            new += "\n"
    else:
        raise ValueError("An edit requires either old or inclusive start/end for whole lines.")
    if src[a:b] == new:
        raise ValueError("No change to source.")
    changed = ws.write(path, src[:a] + new + src[b:])
    meta["edit"] = {"path": path, "line": bisect_right(offsets, a), "before": src[a:b], "after": new}
    return changed


def syntax_errors(ws):
    """Compile bytes with the historic test interpreter; no candidate instructions execute."""
    code = ("import sys\ntry: compile(sys.stdin.buffer.read(), sys.argv[1], 'exec', dont_inherit=True)\n"
            "except (SyntaxError,ValueError) as e:\n print(str(e));sys.exit(1)")
    issues = {}
    for path, raw in sorted(ws.changes().items()):
        res = subprocess.run([str(ws.python), "-I", "-S", "-c", code, path], input=raw, text=True,
                             timeout=8, cwd="/", capture_output=True, env={"PATH": "/usr/bin:/bin"})
        if res.returncode:
            issues[path] = (res.stdout or res.stderr or f"exit {res.returncode}").strip()
    return issues


class Tools(v1.Tools):
    def __init__(self, workspace, issue, group, max_steps=24, features=None):
        if group not in ("A","B","C") or features not in (None, "map_only", "reflection_only", "edit_gate"):
            raise ValueError("Unknown V2 group/features")
        if features and group != {"map_only":"B", "reflection_only":"C", "edit_gate":"C"}[features]:
            raise ValueError("Bridge incompatible with group")
        super().__init__(workspace, issue, "A")
        self.group, self.features, self.max_steps = group, features, max_steps
        self.legacy = features == "edit_gate"
        self.structured = group != "A" and features not in ("map_only", "edit_gate")
        self.guard = group == "C" and features != "reflection_only"
        self.reflect = group == "C"
        if self.legacy:
            self.index = v1.RepoMap(workspace)
        elif group != "A":
            self.index = SourceMap(workspace)
        self.failure_streak = 0
        self.gate_cache = {}

    def initial_messages(self):
        system = v1.TOOLS + EDIT_HINT if self.legacy else BASE
        user = v1.HEADER + self.issue
        if self.index:
            system += v1.MAP_TOOLS if self.legacy else MAP_HINT
            initial_query = self.issue if self.legacy else self.issue.split("\n", 1)[-1]
            label = "Relevant AST definitions (ranked by words in the issue):" if self.legacy else "Relevant AST definitions:"
            user += "\n\n" + label + "\n" + self.index.search(initial_query)
        if self.guard:
            system += GATE_HINT
        system += f" You have at most {self.max_steps} actions. Each JSON reply uses one action."
        return [{"role": "system", "content": system}, {"role":"user","content":user}]

    def search(self, action, meta):
        query = v1.field(action, "query")
        if not query.strip() or len(query)>1024:
            raise ValueError("Use a nonempty literal of at most 1024 characters.")
        scope = v1.field(action, "scope", "source")
        prefix = tuple(p+"/" for p in self.workspace.source_dirs)
        if scope not in ("source", "tests", "all"):
            raise ValueError("Choose scope source, tests or all.")
        hits = []
        for path in self.workspace.files():
            if scope == "source" and not path.startswith(prefix) or scope == "tests" and not path.startswith("tests/"):
                continue
            try:
                src = self.workspace.read(path)
            except (ValueError,OSError):
                continue
            for n, line in enumerate(lf_lines(src), 1):
                if query.casefold() in line.casefold():
                    hits.append((path,n,line[:400]))
                    if len(hits) >= 1000:
                        break
            if len(hits) >= 1000:
                break
        meta["search"] = {"scope":scope,"hits":len(hits),"files":len(set(h[0] for h in hits))}
        if not hits:
            return "No literal matches. Try one shorter identifier or change scope."
        if not self.structured:
            return "\n".join(f"{path}:{n}:{line}" for path,n,line in hits)
        # Promote executable branches and attribute uses over repeated references in comments and docs.
        anchors = {(path,n) for path,rows in self.index.by_path.items() for _,n,kind,_,_ in rows if kind!="definition"}
        hits.sort(key=lambda h: ((h[0],h[1]) not in anchors, h[0], h[1]))
        by_path = defaultdict(list)
        for path, n, line in hits:
            by_path[path].append((n,line))
        rows = [f"{len(hits)} literal hits in {len(by_path)} files; scope={scope}"]
        for offset in range(max(map(len, by_path.values()))):
            for path, entries in by_path.items():
                if offset < len(entries):
                    n, line = entries[offset]
                    rows.append(f"{path}:{n}:{line}")
            if sum(map(len,rows))>=3500:
                break
        return "\n".join(rows)

    def gate(self, reasons):
        ds = self.workspace.diff()
        digest = hashlib.sha256(ds.encode()).hexdigest()
        if digest in self.gate_cache:
            return {**self.gate_cache[digest], "cached":True, "reasons":reasons}
        stats = v1.inspect_diff(ds)
        syntax = syntax_errors(self.workspace)
        test = self.workspace.pytest()
        result = {**stats, **test, "diff":ds, "syntax_errors":syntax, "digest":digest,
                  "passed":bool(ds) and not syntax and not stats["trailing_whitespace"] and sandbox.green(test)}
        self.gate_cache[digest] = result
        return {**result, "cached":False, "reasons":reasons}

    def dispatch(self, action, meta):
        tool = action["tool"]
        if not self.inspected and tool not in ("read","search","files","map"):
            if tool == "edit":
                path = v1.field(action, "path")
                if self.workspace._source(path):
                    src = self.workspace.read(path)
                    rows = lf_lines(src)
                    old = action.get("old")
                    pos = src.find(old) if isinstance(old, str) and old else -1
                    inferred = src.count("\n", 0, pos) + 1 if pos >= 0 else 1
                    first = edit_bound(action, "start", inferred)
                    last = edit_bound(action, "end", first)
                    if 1 <= first <= last <= len(rows):
                        center = (first + last) // 2
                        lo, hi = max(1, center - 5), min(len(rows), center + 5)
                        excerpt = "\n".join(f"{n}|{rows[n-1]}" for n in range(lo, hi + 1))
                        self.inspected = True
                        meta["inspection_recovery"] = {"path": path, "read_range": [lo, hi],
                                                       "requested_range": [first, last]}
                        obs = (f"First edit was read-only. Actual source in {path}:\n{excerpt}\n"
                               "Review these lines, then send the corrected edit with their current 1-based numbers.")
                        return obs, "continue", ("inspect", path), False
            raise ValueError('Start with {"tool":"files","query":"src/"} or read an actual package file.')
        if tool == "read":
            path = v1.field(action, "path")
            rows = lf_lines(self.workspace.read(path))
            start = int(action.get("start", 1))
            stop = min(len(rows), start + max(1, min(int(action.get("lines",45)),100)) - 1)
            if not 1 <= start <= max(1,len(rows)):
                raise ValueError(f"File has {len(rows)} lines. Use a 1-based start.")
            self.inspected = True
            meta["read_range"] = [start,stop]
            return "\n".join(f"{n}|{rows[n-1]}" for n in range(start,stop+1)), "continue", None, True
        if tool == "edit":
            return edit(self.workspace, action, meta), "continue", None, True
        if tool == "search" and not self.legacy:
            obs = self.search(action,meta)
            self.inspected = True
            return obs, "continue", None, True
        if tool == "finish":
            return "Submitted.", "submitted", None, True
        return super().dispatch(action,meta)

    def reflect_hint(self, action, meta):
        tool = action.get("tool")
        if self.legacy:
            return "Repeated the same outcome. Reconsider the assumption, inspect a different call site or try a smaller edit."
        if "edit_diagnostic" in meta:
            anchors = meta["edit_diagnostic"]["anchors"]
            if anchors:
                path = action.get("path")
                lo = max(1, anchors[(self.failure_streak-2) % len(anchors)]-3)
                return "Switch to whole-line edits. First read exact context: " + json.dumps(
                    {"tool":"read","path":path,"start":lo,"lines":10})
        if tool == "test":
            if "test" in meta:
                return "Find the first failing source frame in the traceback. Read its caller before editing again."
            return 'Discover a real test path with {"tool":"files","query":"tests/test_"} or run {"tool":"test"}.'
        if tool in ("read", "map", "search", "files"):
            return 'This lookup repeated. Trace the caller of a concrete identifier or inspect an existing test with scope="tests".'
        if tool in ("finish","edit","write"):
            return "Read the first diagnostic and inspect the exact surrounding lines. Narrow the change to one behavior."
        return 'Send one complete JSON object with quoted keys and escaped newlines. Begin with {"tool":"files","query":"src/"}.'


    def step(self, raw, step, remaining):
        meta = {"reflection":False}
        action = {}
        try:
            action = v1.parse_action(raw)
            obs, status, failure, ok = self.dispatch(action, meta)
        except (ValueError, OSError, TypeError, KeyError, RuntimeError) as e:
            obs, status, ok = f"Tool error ({type(e).__name__}): {e}", "continue", False
            failure = (action.get("tool","parse"),obs.split("\n",1)[0])
        tool = action.get("tool")
        source_edit = "edit" in meta and self.workspace._source(meta["edit"]["path"])
        meta["source_edited"] = bool(source_edit)
        if source_edit and self.index and not self.legacy:
            self.index.update(meta["edit"]["path"])
        if self.guard:
            reasons = [r for r, use in (("edit",source_edit),("finish",tool=="finish" and status=="submitted"),
                                         ("reserve",remaining==2),("cap",remaining==0)) if use]
            if reasons:
                gate = meta["gate"] = self.gate(reasons)
                if not gate["passed"]:
                    status = "continue"
                    ok = False
                    failure = ("gate", gate["code"], tuple(gate["syntax_errors"]), bool(gate["diff"]))
                if tool=="finish":
                    obs = "Submitted." if gate["passed"] else "Finish blocked by the public checks."
                if "edit_diagnostic" in meta:
                    header, _, preview = obs.partition("\n")
                    obs = header + "\n" + v1.clipped(preview, 900)
                else:
                    obs = v1.clipped(obs, 1050)
                obs += (f"\nDiff +{gate['added']}/-{gate['removed']}; syntax: " +
                    (str(gate["syntax_errors"]) if gate["syntax_errors"] else "OK") +
                    f"; smoke exit {gate['code']}; trailing whitespace lines={gate['trailing_whitespace']}.\n" +
                    v1.condensed(gate["output"],"test",1100) + "\n" + v1.clipped(gate["diff"],900))
                if not gate["passed"]:
                    obs += "\nFix the first diagnostic or supply a nonempty focused source edit, then finish."
                if remaining==2:
                    obs += "\nTwo actions left. Repair the first failing check now or submit a verified fix."
        invalid_edit = tool in ("edit","write") and not ok and "edit" not in meta
        if failure is None and tool in ("files","map","read","search"):
            failure = (tool,json.dumps(action,sort_keys=True),obs)
        repeat = failure is not None and failure==self.last_failure or invalid_edit and self.last_invalid_edit
        self.failure_streak = self.failure_streak + 1 if repeat else 1
        self.last_failure, self.last_invalid_edit = failure, invalid_edit
        meta["raw_observation_chars"] = len(obs)
        cap = 3000 if self.legacy else 3500
        if "edit_diagnostic" in meta:
            # Compact ranges on the first line must remain visible even on files with many ambiguous matches.
            header, _, context = obs.partition("\n")
            obs = header + "\n" + v1.clipped(context, max(500, cap-len(header)))
        else:
            obs = v1.condensed(obs,tool,cap) if self.legacy or (self.structured and tool=="test") else v1.clipped(obs,cap)
        if self.reflect and repeat:
            obs += "\n" + self.reflect_hint(action,meta)
            meta["reflection"] = True
        return action, obs + f"\n[{remaining} actions remaining]", ok, meta, status


def run(workspace, issue: str, group: str, trace: Path, *, max_steps=24, token_budget=96000, max_output=640, backend=None, features=None):
    """Use the V1 request ledger with V2 tool actions, per-turn checks and feature flags."""
    if group not in ("A", "B", "C") or min(max_steps, token_budget, max_output) <= 0:
        raise ValueError("Unknown group or non-positive budget")
    if backend is None:
        from . import model as backend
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

        record({"event": "init", "version": 2, "group": group, "features": features, "messages": messages, "limits": limits})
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
        summary.update(status=status, tokens=summary["input_tokens"] + summary["output_tokens"],
                       seconds=round(time.monotonic() - started, 4), changed_paths=sorted(workspace.changes()))
        record({"event": "finish", **summary})
    return summary
