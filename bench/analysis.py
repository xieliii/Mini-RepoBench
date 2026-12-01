"""Attribute post-submission outcomes from recorded evidence and compare identical cases."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from statistics import mean, median

from .sandbox import green


ROOT = Path(__file__).resolve().parents[1]
GROUPS = ("A", "B", "C")
LABELS = {
    "resolved": "隐藏回归与公开冒烟均通过",
    "judge_inconclusive": "裁判未产生有效的测试通过或失败计数",
    "candidate_import_failure": "候选源码导致语法或导入错误，阻断测试收集",
    "public_regression": "破坏父版本公开冒烟用例",
    "selftest_gap": "最终源码通过自写测试，隐藏用例仍失败",
    "other_file_patch": "提交仅修改了历史修复以外的文件",
    "other_site_patch": "提交涉及历史修复文件，但改动位置不相交",
    "overlapping_site_failure": "改到历史修复位置，隐藏行为仍错误",
    "edit_rejected": "尝试编辑源码，工具拒绝且最终无源码补丁",
    "repeated_tool_error": "结尾连续工具报错且无源码补丁",
    "repeated_lookup": "结尾连续重复同一查询且无源码补丁",
    "protocol_loop": "结尾连续两次无法解析模型指令且无源码补丁",
    "test_target_loop": "结尾连续两次测试目标无效或未收集到用例，且无源码补丁",
    "no_gold_file_read": "未直接读取历史修复文件且无源码补丁",
    "no_source_change": "读取了历史修复文件，最终无源码补丁",
}
COSTS = ("turns", "input_tokens", "output_tokens", "tokens", "solver_seconds", "elapsed_seconds")


def changed_lines(patch):
    """Index changed parent lines. A pure insertion uses its preceding parent line."""
    changed = {}
    path = old_line = None
    deletions = False
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            path = old_line = None
        elif old_line is None and line.startswith("+++ "):
            path = line[4:].split("\t")[0].removeprefix("b/")
        elif line.startswith("@@ "):
            left = re.match(r"@@ -(\d+)(?:,(\d+))?", line)
            old_line = int(left[1]) + int(left[2] == "0")
            deletions = False
            changed.setdefault(path, set())
        elif old_line is not None:
            if line.startswith("-"):
                changed[path].add(old_line)
                old_line += 1
                deletions = True
            elif line.startswith("+"):
                if not deletions:
                    # A hunk with no context uses -N,0 for an insertion *after* N.
                    changed[path].add(max(0, old_line - 1))
            elif line.startswith(" "):
                old_line += 1
                deletions = False
    return changed


ERROR_TYPES = {
    "action_format": "JSON 或动作格式错误", "edit_anchor": "编辑片段无法唯一匹配",
    "test_target": "无对应测试目标或未收集到用例", "test_failure": "pytest 已执行并报告失败",
    "test_startup": "pytest 启动或收集出错", "test_timeout": "pytest 超时",
    "path_read": "文件或行号不可读", "scope": "写入超出工具允许范围",
    "no_op_edit": "编辑未产生差异", "gate_empty": "门禁收到空源码补丁",
    "gate_whitespace": "门禁检测到行末空白", "gate_public": "门禁冒烟未通过",
    "other": "其他工具调用失败",
}


def _error_type(turn):
    tool = turn["action"].get("tool")
    obs, meta = turn["observation"], turn["meta"]
    if not tool or "Tool error (JSONDecodeError)" in obs:
        return "action_format"
    if "gate" in meta:
        gate = meta["gate"]
        if not gate["diff"]:
            return "gate_empty"
        return "gate_whitespace" if gate["trailing_whitespace"] else "gate_public"
    if "test" in meta:
        code = meta["test"]["code"]
        return {1: "test_failure", 5: "test_target", 124: "test_timeout"}.get(code, "test_startup")
    if "Missing or out-of-scope test target" in obs:
        return "test_target"
    if "must match exactly once" in obs:
        return "edit_anchor"
    if "No effective edit" in obs or "Edit makes no change" in obs:
        return "no_op_edit"
    if "Writes require" in obs or "Write is for" in obs:
        return "scope"
    if tool == "read":
        return "path_read"
    return "other"


def _terminal_pattern(turns, public_submission):
    # The last A/B finish merely submits the current state and has no diagnostic output.
    seq = turns[:-1] if public_submission and turns and turns[-1]["action"].get("tool") == "finish" else turns
    if len(seq) < 2:
        return None
    a, b = seq[-2:]
    ta, tb = (t["action"].get("tool", "") for t in (a, b))
    if not a["ok"] and not b["ok"]:
        return {"kind": "repeated_tool_error", "steps": [a["step"], b["step"]],
                "tools": [ta, tb]}
    if ta == tb and ta in ("read", "map", "search", "files") and a["action"] == b["action"]:
        # C may append a different reflection to an otherwise identical successful observation.
        return {"kind": "repeated_lookup", "steps": [a["step"], b["step"]], "tools": [ta, tb]}
    return None


def _error_signature(turn):
    tool = turn["action"].get("tool")
    message = re.sub(r"\n\[\d+ actions remaining\]$", "", turn["observation"])
    message = message.split("\nRepeated the same outcome.")[0]
    if tool == "test":
        message = "\n".join(s for s in message.splitlines()
                            if s.lstrip().startswith(("FAILED ", "ERROR ", "E "))) or message
        return tool, json.dumps(turn["action"].get("target"), sort_keys=True), re.sub(r"\d+\.\d+s", "<time>", message)
    if "gate" in turn["meta"]:
        gate = turn["meta"]["gate"]
        return tool, gate["diff"], gate["code"]
    return tool, message


def _collection_failure(result, submitted):
    output = result.get("output", "")
    if result["code"] not in (2, 4):
        return None
    errors = list(re.finditer(
        r"(?m)^\s*(?:E\s+)?(SyntaxError|IndentationError|TabError|ImportError|ModuleNotFoundError|NameError|AttributeError|TypeError):",
        output))
    if errors:
        # The deepest reported frame must belong to submitted source. An earlier import
        # in that file does not by itself explain a missing dependency elsewhere.
        frames = list(re.finditer(r'(?:File "([^"]+)", line (\d+)|^([^\n:]+\.py):(\d+): in )',
                                  output[:errors[-1].start()], re.M))
        if frames:
            frame = frames[-1]
            path = frame[1] or frame[3]
            if path in submitted:
                return {"exception": errors[-1][1], "file": path, "line": int(frame[2] or frame[4])}
    return None


def _test_verdict(result, collection_failure=None):
    if green(result):
        return "pass"
    if collection_failure:
        return "fail"
    if result["code"] in (1, 2):
        counted = any(result["counts"].get(k, 0) for k in ("failed", "error", "errors"))
        # Shutdown warnings may follow pytest's counts; retain the recorded verdict
        # and use pytest's own per-node failure lines as independent failure evidence.
        node_failure = re.search(r"(?m)^(?:FAILED|ERROR) tests/\S+", result.get("output", ""))
        if counted or node_failure:
            return "fail"
    return "inconclusive"


def attribute(case, result, events, oracle_patch, submission_patch):
    """One exclusive symptom label plus independent trace evidence; no model-state inference."""
    gold = changed_lines(oracle_patch)
    submitted = changed_lines(submission_patch)
    if not gold or None in gold or None in submitted:
        raise ValueError("Expected well-formed source diffs with changed lines")
    turns = [e for e in events if e["event"] == "turn"]
    summary = result["summary"]
    if not turns or summary["turns"] != len(turns):
        raise ValueError("Trajectory/summary turn mismatch")
    source_prefix = case["src_root"] + "/"
    read_files, read_gold_line, seen = set(), [], []
    edited_files, authored_tests = set(), set()
    source_edits, rejected_edits, selftest_passes, errors, gates, reflections = [], [], [], [], [], []
    init = events[0]["messages"][-1]["content"].partition("Relevant AST definitions")[2]
    initial_map = sorted(p for p in gold if p + ":" in init)
    repeated_error_pairs, identical_errors, error_types = [], [], []
    for i, turn in enumerate(turns):
        action = turn["action"]
        tool, path = action.get("tool"), action.get("path", "")
        path = path if isinstance(path, str) else ""
        step, obs, ok = turn["step"], turn["observation"], turn["ok"]
        if tool == "read" and ok:
            read_files.add(path)
            # Count only numbered lines actually shown, before any edit shifts that file's offsets.
            if path in gold and path not in edited_files:
                visible = {int(n) for n in re.findall(r"(?m)^(\d+)\|", obs)}
                overlap = sorted(visible & gold[path])
                if overlap:
                    read_gold_line.append({"step": step, "path": path, "parent_lines": overlap})
        if tool in ("files", "map", "search") and ok:
            hits = [p for p in gold if re.search(r"(?m)^" + re.escape(p) + r"(?=[:\n]|$)", obs)]
            if hits:
                seen.append({"step": step, "tool": tool, "paths": sorted(hits)})
        if tool in ("edit", "write") and path.startswith(source_prefix):
            if ok:
                edited_files.add(path)
                source_edits.append(step)
            else:
                rejected_edits.append(step)
        if tool == "write" and ok and path.startswith("tests/test_agent_"):
            authored_tests.add(path)
        if tool == "test" and ok and isinstance(action.get("target"), str):
            target = action["target"].partition("::")[0]
            if target in authored_tests and re.search(r"\b[1-9]\d* passed\b", obs):
                selftest_passes.append({"step": step, "target": action["target"]})
        if not ok:
            errors.append(step)
            error_types.append({"step": step, "type": _error_type(turn)})
            if i and not turns[i-1]["ok"]:
                pair = [turns[i-1]["step"], step]
                repeated_error_pairs.append(pair)
                if _error_signature(turn) == _error_signature(turns[i-1]):
                    identical_errors.append(pair)
        if turn["meta"].get("reflection"):
            reflections.append(step)
        if "gate" in turn["meta"]:
            gate = turn["meta"]["gate"]
            gates.append({"step": step, "passed": gate["passed"], "smoke_code": gate["code"],
                          "added": gate["added"], "removed": gate["removed"]})
    overlapping = {p: sorted(gold[p] & submitted[p]) for p in gold.keys() & submitted.keys()}
    overlapping = {p: lines for p, lines in overlapping.items() if lines}
    final_selftest = [s for s in selftest_passes if s["step"] > max(source_edits, default=0)]
    collection_failures = {k: error for k in ("public", "hidden")
                           if (error := _collection_failure(result["judge"][k], submitted))}
    public, hidden = [_test_verdict(result["judge"][k], collection_failures.get(k)) for k in ("public", "hidden")]
    resolved = result["judge"]["resolved"]
    if resolved != (public == hidden == "pass"):
        raise ValueError("Contradictory judge verdict")
    pattern = _terminal_pattern(turns, summary["status"] == "submitted")
    if resolved:
        label = "resolved"
    elif collection_failures:
        label = "candidate_import_failure"
    elif public == "inconclusive" or hidden == "inconclusive":
        label = "judge_inconclusive"
    elif public == "fail":
        label = "public_regression"
    elif submitted and final_selftest:
        label = "selftest_gap"
    elif submitted:
        if overlapping:
            label = "overlapping_site_failure"
        elif gold.keys() & submitted.keys():
            label = "other_site_patch"
        else:
            label = "other_file_patch"
    elif rejected_edits and not source_edits:
        label = "edit_rejected"
    elif pattern:
        label = pattern["kind"]
        if label == "repeated_tool_error":
            terminal = {e["type"] for e in error_types if e["step"] in pattern["steps"]}
            if terminal == {"action_format"}:
                label = "protocol_loop"
            elif terminal == {"test_target"}:
                label = "test_target_loop"
    elif not read_files.intersection(gold):
        label = "no_gold_file_read"
    else:
        label = "no_source_change"
    return {
        "case": case["id"], "project": case["project"], "group": result["group"],
        "resolved": resolved, "label": label, "status": summary["status"], "public": public,
        "hidden": hidden, "candidate_collection_errors": collection_failures, "gold_files": sorted(gold), "written_files": sorted(submitted),
        "read_gold_files": sorted(read_files.intersection(gold)), "visible_gold_lines": read_gold_line,
        "initial_map_gold_files": initial_map, "discovery_hits": seen, "overlapping_parent_lines": overlapping,
        "source_edit_steps": source_edits, "rejected_source_edit_steps": rejected_edits,
        "final_source_selftest_passes": final_selftest, "tool_error_steps": errors, "tool_errors": error_types,
        "consecutive_error_pairs": repeated_error_pairs, "same_error_pairs": identical_errors, "terminal_pattern": pattern,
        "reflection_steps": reflections, "gates": gates, "turns": len(turns),
        "input_tokens": summary["input_tokens"], "output_tokens": summary["output_tokens"],
        "tokens": summary["tokens"], "solver_seconds": summary["seconds"], "elapsed_seconds": result["elapsed_seconds"],
    }


def aggregate(rows):
    by_group = {g: {r["case"]: r for r in rows if r["group"] == g} for g in GROUPS}
    ids = list(by_group["A"])
    if not ids or len(rows) != len(ids) * 3 or any(set(items) != set(ids) for items in by_group.values()):
        raise ValueError("Expected one complete A/B/C triple per case")
    groups, paired = {}, {}
    for g, data in by_group.items():
        trials = list(data.values())
        n = len(trials)
        resolved = sum(r["resolved"] for r in trials)
        failed = n - resolved
        labels = Counter(r["label"] for r in trials if not r["resolved"])
        groups[g] = {
            "n": n, "resolved": resolved, "failed": failed,
            "resolved_rate_pct": round(100 * resolved / n, 2),
            "mean": {k: round(mean(r[k] for r in trials), 3) for k in COSTS},
            "median": {k: round(median(r[k] for r in trials), 3) for k in COSTS},
            "failure_counts": dict(sorted(labels.items())),
            "failure_share_pct": {k: round(100*v/failed, 2) for k, v in sorted(labels.items())},
            "status_counts": dict(Counter(r["status"] for r in trials)),
            "tool_error_type_counts": dict(Counter(e["type"] for r in trials for e in r["tool_errors"])),
            "tool_error_type_cases": dict(Counter(k for r in trials for k in {e["type"] for e in r["tool_errors"]})),
            "gold_file_read_cases": sum(bool(r["read_gold_files"]) for r in trials),
            "gold_line_read_cases": sum(bool(r["visible_gold_lines"]) for r in trials),
            "nonempty_submission_cases": sum(bool(r["written_files"]) for r in trials),
            "consecutive_error_cases": sum(bool(r["consecutive_error_pairs"]) for r in trials),
            "same_error_cases": sum(bool(r["same_error_pairs"]) for r in trials),
            "reflection_cases": sum(bool(r["reflection_steps"]) for r in trials),
            "reflection_count": sum(len(r["reflection_steps"]) for r in trials),
            "gate_checks": sum(len(r["gates"]) for r in trials),
            "passed_gate_checks": sum(sum(gate["passed"] for gate in r["gates"]) for r in trials),
        }
    for g1, g2 in (("A", "B"), ("B", "C"), ("A", "C")):
        transitions = {}
        gains, losses, both = [], [], []
        deltas = {k: [] for k in COSTS}
        for cid in ids:
            a, b = by_group[g1][cid], by_group[g2][cid]
            transitions.setdefault(a["label"], {}).setdefault(b["label"], []).append(cid)
            if a["resolved"] != b["resolved"]:
                (gains if b["resolved"] else losses).append(cid)
            elif a["resolved"]:
                both.append(cid)
            for k in COSTS:
                deltas[k].append(b[k] - a[k])
        already_counted = set(gains + losses + both)
        paired[g1 + "_" + g2] = {"gains": gains, "losses": losses, "both_pass": both,
                                  "both_fail": [i for i in ids if i not in already_counted],
                                  "mean_difference": {k: round(mean(v), 3) for k, v in deltas.items()},
                                  "transitions": transitions}
    return {"groups": groups, "paired": paired}


def _table(columns, rows):
    return "\n".join("| " + " | ".join(map(str, row)) + " |" for row in
                     [columns, ["---"] * len(columns), *rows])


def markdown(data):
    groups, paired = data["groups"], data["paired"]
    summary = []
    for g, d in groups.items():
        m = d["mean"]
        summary.append([g, f"{d['resolved']}/{d['n']}", f"{d['resolved_rate_pct']:.1f}%",
                        f"{m['turns']:.2f}", f"{m['input_tokens']:.0f}", f"{m['output_tokens']:.0f}",
                        f"{m['solver_seconds']:.2f}", f"{m['elapsed_seconds']:.2f}"])
    parts = ["# 配对实验统计", "每组分母包括预算耗尽的答卷。解题要求同一份源码同时通过隐藏用例和父版本冒烟用例。",
             _table(["组", "通过/总题", "解决率", "平均轮数", "输入 token/题", "输出 token/题",
                     "作答秒/题", "含裁判秒/题"], summary), "## 失败分布",
             "每格给出题数和占本组失败数的百分比。每道失败题只归入一个主类别。公开回归优先于源码位置，自写测试通过必须发生在最后一次成功源码编辑之后。"]
    labels = []
    for key, name in LABELS.items():
        if key == "resolved":
            continue
        counts = [d["failure_counts"].get(key, 0) for d in groups.values()]
        if any(counts):
            labels.append([name, *[f"{n} ({100*n/d['failed']:.1f}%)" if d["failed"] else "0 (—)"
                                    for n, d in zip(counts, groups.values())]])
    parts += [_table(["轨迹和裁判可观测类别", *GROUPS], labels),
              "源码定位采用历史补丁的父版本行号。纯插入映射到插入点前一行。读对行只计实际返回给模型的行，且该文件当时尚未被修改。替代修复可在别处完成，位置不重合只用于描述失败答卷。",
              "## 机制与配对变化"]
    parts += [_table(["观测项", *GROUPS], [[label, *[d[k] for d in groups.values()]] for k, label in (
        ("gold_file_read_cases", "读过历史修复文件的题数"), ("gold_line_read_cases", "读到对应父版本行的题数"),
        ("nonempty_submission_cases", "非空源码补丁题数"), ("consecutive_error_cases", "发生连续两次工具失败的题数"),
        ("same_error_cases", "连续重复相同错误的题数"), ("reflection_count", "反思提示总次数"), ("gate_checks", "门禁执行次数"),
        ("passed_gate_checks", "门禁通过次数"))])]
    parts += ["## 失败动作", "下表按工具实际返回的错误分类。每格依次给出失败动作次数与受影响题数，同一题可触发多类错误。",
              _table(["失败动作的直接原因", *GROUPS],
                     [[name, *[f"{d['tool_error_type_counts'].get(key, 0)} / {d['tool_error_type_cases'].get(key, 0)}"
                               for d in groups.values()]] for key, name in ERROR_TYPES.items()
                      if any(d["tool_error_type_counts"].get(key) for d in groups.values())]),
              "## 同题转移"]
    for transition, d in paired.items():
        label = transition.replace("_", " → ")
        parts += [f"### {label}", _table(["改善", "退化", "均通过", "均失败", "平均轮数变化", "平均 token 变化",
                                        "平均作答秒数变化"], [[len(d["gains"]), len(d["losses"]), len(d["both_pass"]),
                                        len(d["both_fail"]), d["mean_difference"]["turns"], d["mean_difference"]["tokens"],
                                        d["mean_difference"]["solver_seconds"]]]),
                  _table(["起始类别", "后续类别", "同题转移数", "题号"],
                         [[LABELS[a], LABELS[b], len(cases), "、".join(cases)] for a, dest in sorted(d["transitions"].items())
                          for b, cases in sorted(dest.items())])]
    parts += ["## 证据范围", "相邻工具失败只描述连续性。定位、编辑、门禁与解题率之间的关联来自同题单次执行。每组同时调整了成套机制，无法从单次配对结果估算其中一项的独立贡献。隐藏用例和补丁仅在交卷后的分析中使用。",
              f"运行目录中保存了 {data['error_attempts']} 次产生 error.json 的未完成尝试。这些尝试单独保存在 .attempts，未计入已完成轨迹。",
              "每道题的工具错误步骤、门禁结果、定位行、同题标签转移及成本见 [summary.json](summary.json)。"]
    return "\n\n".join(parts) + "\n"


def read_trace(path):
    # LF is the JSONL record terminator. U+0085 and U+2028 may occur inside JSON strings.
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream]


def analyze(out, cases):
    rows = []
    for case in cases:
        oracle_patch = (ROOT / case["patch_dir"] / "source.patch").read_text()
        for g in GROUPS:
            directory = out / g / case["id"]
            record = json.loads((directory / "result.json").read_text())
            if (record["case"], record["group"]) != (case["id"], g):
                raise ValueError("Result identity mismatch")
            events = read_trace(directory / "trajectory.jsonl")
            rows.append(attribute(case, record, events, oracle_patch, (directory / "submission.patch").read_text()))
    result = {**aggregate(rows), "trials": rows, "labels": LABELS,
              "error_attempts": len(list((out / ".attempts").glob("*/error.json")))}
    (out / "summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    (out / "analysis.md").write_text(markdown(result))
    return result


def main():
    from . import corpus

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "results/reference")
    result = analyze(parser.parse_args().out, corpus.cases())
    print(json.dumps({g: d["resolved_rate_pct"] for g, d in result["groups"].items()}))


if __name__ == "__main__":
    main()
