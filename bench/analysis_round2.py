"""Paired estimates for the frozen interventions. No inference and no oracle file reads."""
import argparse
from collections import Counter
from math import comb
from pathlib import Path
from statistics import mean
import json

from . import analysis, corpus, failures_round2, round2, sandbox

PAIRS = [
    ("round1-c", "general-v1c", "V1 预算变化"),
    ("general-v1c", "general-edit-gate", "仅升级编辑与门禁"),
    ("general-edit-gate", "general-v2c", "再升级定位、搜索和反思"),
    ("general-v1c", "general-v2c", "同模型同预算的 V2 总效应"),
    ("general-v2c", "coder-v2c", "同一 V2-C 更换模型"),
    ("coder-v2a", "coder-map", "加入行级 AST 索引"),
    ("coder-map", "coder-v2b", "加入搜索排序与上下文降噪"),
    ("coder-v2b", "coder-reflect", "加入重复错误反思"),
    ("coder-reflect", "coder-v2c", "加入自动反馈与单次交卷门禁"),
]


def trial(folder, case):
    result = json.loads((folder / "result.json").read_text())
    events = analysis.read_trace(folder / "trajectory.jsonl")
    turns = events[1:-1]
    if result["case"] != case["id"] or len(turns) != result["summary"]["turns"]:
        raise ValueError(f"Inconsistent trial: {folder}")
    src = case["src_root"] + "/"
    edits = [t for t in turns if t["action"].get("tool") == "edit"
             and str(t["action"].get("path", "")).startswith(src)]
    applied = [t for t in edits if t["meta"].get("source_edited", t["ok"])]
    anchors = [t for t in edits if "edit_diagnostic" in t["meta"] or (
        not t["ok"] and "must match exactly once" in t.get("observation", ""))]
    recovered = [t for t in anchors if any(
        later["action"]["path"] == t["action"]["path"] and 0 < later["step"] - t["step"] <= 3
        for later in applied)]
    scoped = [t for t in edits if any(k in t["action"] for k in ("start_line", "end_line", "start", "end"))]
    public = sandbox.green(result["judge"]["public"])
    hidden = sandbox.green(result["judge"]["hidden"])
    patch = (folder / "submission.patch").read_bytes()
    nonempty = bool(patch)
    actions = [t["action"] or {"unparsed_response": t["assistant"]} for t in turns]
    resolved = result["judge"]["resolved"]
    if resolved != (public and hidden):
        raise ValueError(f"Inconsistent verdict: {folder}")
    gates = [t["meta"]["gate"] for t in turns if "gate" in t["meta"]]
    tests = [t for t in turns if t["action"].get("tool") == "test"]
    cost = result["summary"]
    return {
        "case": case["id"], "project": case["project"], "resolved": resolved, "valid": nonempty and public,
        "outcome": failures_round2.classify(turns, result, nonempty),
        "patch_sha256": round2.experiment.digest(patch),
        "actions_sha256": round2.experiment.digest(json.dumps(actions, sort_keys=True).encode()),
        "nonempty": nonempty, "public": public, "hidden": hidden, "edit_attempts": len(edits),
        "edit_applied": len(applied), "ranged_attempts": len(scoped),
        "ranged_applied": sum(t["meta"].get("source_edited", t["ok"]) for t in scoped),
        "diagnostic_turns": [t["step"] for t in edits if "edit_diagnostic" in t["meta"]],
        "anchor_rejections": len(anchors), "anchor_recoveries": len(recovered),
        "gate_events": len(gates), "gate_case": bool(gates),
        "gate_smokes": sum(not g.get("cached", False) for g in gates),
        "gate_rejections": sum(not g["passed"] for g in gates),
        "search_calls": sum(t["action"].get("tool") == "search" for t in turns),
        "test_calls": len(tests),
        "test_observations_over_3500": sum(t["meta"]["raw_observation_chars"] > 3500 for t in tests),
        "reflections": cost["reflection_count"], "stop": cost["status"], "turns": cost["turns"],
        "input_tokens": cost["input_tokens"], "output_tokens": cost["output_tokens"], "tokens": cost["tokens"],
        "seconds": cost["seconds"], "total_seconds": result["elapsed_seconds"],
    }


def summarize(rows):
    n = len(rows)
    def total(k):
        return sum(r[k] for r in rows)
    attempts = total("edit_attempts")
    fields = ("resolved", "valid", "nonempty", "public", "hidden", "edit_applied", "edit_attempts",
              "ranged_attempts", "ranged_applied", "gate_events", "gate_case", "gate_smokes",
              "gate_rejections", "reflections", "anchor_rejections", "anchor_recoveries",
              "search_calls", "test_calls", "test_observations_over_3500")
    return {"n": n, **{k: total(k) for k in fields},
            "edit_success_pct": (100 * total("edit_applied") / attempts) if attempts else None,
            "edit_case": sum(bool(r["edit_attempts"]) for r in rows),
            "edited_case": sum(bool(r["edit_applied"]) for r in rows),
            "diagnostic_turns": sum(len(r["diagnostic_turns"]) for r in rows),
            "outcomes": dict(Counter(r["outcome"] for r in rows)),
            "stop": dict(Counter(r["stop"] for r in rows)),
            "mean": {k: mean(r[k] for r in rows) for k in
                     ("turns","input_tokens","output_tokens","tokens","seconds","total_seconds")},
            "by_project": {p: {"resolved": sum(r["resolved"] for r in rows if r["project"] == p),
                               "n": sum(r["project"] == p for r in rows)} for p in ("click","jinja")}}


def paired(left, right):
    a = {r["case"]: r for r in left}
    b = {r["case"]: r for r in right}
    if set(a) != set(b) or len(left) != len(right) or len(a) != len(left):
        raise ValueError("Unpaired or duplicate trials")
    res = {}
    for metric in ("resolved","nonempty","valid","public","gate_case"):
        gain = sorted(k for k in a if b[k][metric] and not a[k][metric])
        loss = sorted(k for k in a if a[k][metric] and not b[k][metric])
        discordant = len(gain) + len(loss)
        p = min(1., 2 * sum(comb(discordant,k) for k in range(min(len(gain),len(loss))+1))/2**discordant)
        res[metric] = {"gains": gain, "losses": loss, "delta_pp": 100*(len(gain)-len(loss))/len(a),
                       "exact_p": p}
    res["mean_delta"] = {k: mean(b[c][k]-a[c][k] for c in a) for k in ("turns","tokens","seconds")}
    res["same_action_cases"] = sorted(c for c in a if a[c]["actions_sha256"] == b[c]["actions_sha256"])
    res["same_patch_cases"] = sorted(c for c in a if a[c]["patch_sha256"] == b[c]["patch_sha256"])
    return res


def analyze(out):
    spec = json.loads((out / "protocol.json").read_text())
    cases = corpus.cases()
    if spec["cases"] != [c["id"] for c in cases] or set(spec["arms"]) != set(round2.ARMS):
        raise ValueError("Missing or unmatched Round 2 arms")
    sources = {"round1-c": round2.ROOT / "results/reference/C", **{k: out/k for k in spec["arm_order"]}}
    trials = {k: [trial(path/c["id"], c) for c in cases] for k,path in sources.items()}
    sums = {k: summarize(v) for k,v in trials.items()}
    contrasts = []
    for a,b,label in PAIRS:
        effect = paired(trials[a],trials[b])
        x,y = sums[a]["edit_success_pct"],sums[b]["edit_success_pct"]
        effect["edit_success_delta_pp"] = None if x is None or y is None else y-x
        contrasts.append({"left": a, "right": b, "name": label, **effect})
    return {"arms": sums, "contrasts": contrasts, "trials": trials, "labels": failures_round2.LABELS,
            "attempt_errors": len(list((out / ".attempts").glob("*/error.json")))}


def table(data):
    lines = ["| 组 | 解决 | 编辑成功 / 尝试 | 编辑成功率 | 非空 / 有效补丁 | 公开通过 | 有门禁的题 | 平均轮数 | 平均 token | 平均作答秒 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for k,g in data["arms"].items():
        m=g["mean"]
        rate="—" if g["edit_success_pct"] is None else f"{g['edit_success_pct']:.1f}%"
        lines.append(f"| {k} | {g['resolved']}/{g['n']} | {g['edit_applied']}/{g['edit_attempts']} | {rate} | "
                     f"{g['nonempty']} / {g['valid']} | {g['public']} | {g['gate_case']} | {m['turns']:.2f} | "
                     f"{m['tokens']:,.0f} | {m['seconds']:.2f} |")
    lines += ["", "每对实验使用同样的 25 道题。以下为右侧配置相对左侧配置的变化，pp 表示百分点。", "",
              "| 条件增量 | 两组 | 解决率 Δ pp | 新解决 / 丢失 | 有效补丁率 Δ pp | 编辑成功率 Δ pp | 平均 token Δ | 同动作序列 / 同补丁题数 |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for c in data["contrasts"]:
        r=c["resolved"]; delta=c["edit_success_delta_pp"]
        rate = "—" if delta is None else f"{delta:+.1f}"
        lines.append(f"| {c['name']} | {c['left']} → {c['right']} | {r['delta_pp']:+.0f} | "
                     f"{len(r['gains'])} / {len(r['losses'])} | {c['valid']['delta_pp']:+.0f} | "
                     f"{rate} | {c['mean_delta']['tokens']:+,.0f} | "
                     f"{len(c['same_action_cases'])} / {len(c['same_patch_cases'])} |")
    arms = list(data["arms"])
    lines += ["", "每题只取一个主标签。表内为题数，每列 25 题，每道题对应总样本的 4%。", "",
              "| 观测结果 | " + " | ".join(arms) + " |",
              "| --- | " + " | ".join("---:" for _ in arms) + " |"]
    for name, label in data["labels"].items():
        counts = [data["arms"][arm]["outcomes"].get(name, 0) for arm in arms]
        if any(counts):
            lines.append("| " + label + " | " + " | ".join(map(str, counts)) + " |")
    paired_arms = [a for a in arms if a != "round1-c"]
    lines += ["", "### 同一道题的交卷去向", "",
              "点击单元格查看该次裁判及实际停止原因。解＝已解决，可＝仅公开通过的非空补丁，坏＝公开未通过的非空补丁，空＝没有提交源码差异。",
              "", "| 题号 | " + " | ".join(paired_arms) + " |", "| --- | " + " | ".join("---" for _ in paired_arms) + " |"]
    for group in zip(*(data["trials"][name] for name in paired_arms)):
        case = group[0]["case"]
        cells = []
        for name, row in zip(paired_arms, group):
            if row["case"] != case:
                raise ValueError("Case matrix is not paired")
            label = "空"
            if row["resolved"]:
                label = "解"
            elif row["nonempty"]:
                label = "可" if row["public"] else "坏"
            cells.append(f"[{label}]({name}/{case}/result.json)")
        lines.append(f"| {case} | " + " | ".join(cells) + " |")
    return "\n".join(lines)+"\n"


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=round2.ROOT / "results/round2")
    output=round2.output_dir(p.parse_args().out)
    data=analyze(output)
    round2.experiment.dump(output/"summary.json",data)
    (output/"analysis.md").write_text("# Round 2 配对统计\n\n"+table(data))
    print(table(data))
