"""Pair archived 14B V2-C with all audited test-first submissions, including cutoffs."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

from . import analysis, experiment, failures_round2, sandbox

BASELINE, TREATMENT = "coder-v2c", "coder-v3c"
BASE = experiment.ROOT / "results/round2"
METRICS = ("resolved", "hidden", "public", "nonempty", "valid", "public_only", "authored")
COSTS = ("turns", "input_tokens", "output_tokens", "tokens", "seconds")
WITNESS = ("stable_parent_red", "red_to_green", "upstream_compatible", "green_hidden_gap")
OUTCOMES = {"resolved": "已解决", "public_only": "公开绿、隐藏未过", "empty": "空补丁",
            "public_failure": "非空且公开未过"}
BASELINE_PROBES = {"stable_behavior_failure": "稳定行为失败", "stable_green": "稳定通过",
                   "inconclusive": "结果不确定", "unmeasured": "没有锁定测试"}


def read(path):
    return json.loads(path.read_bytes())


def outcome(row):
    if row["resolved"]:
        return "resolved"
    if not row["nonempty"]:
        return "empty"
    return "public_only" if row["valid"] else "public_failure"


def witness(recording, audited):
    red = audited["stable_parent_red"]
    if recording["red"] != audited["locked"] or audited["locked"] != red:
        raise ValueError("Frozen test and independently reproduced parent red disagree")
    green = red and audited["stable_candidate_green"]
    probe = audited["v2_patch_outcome"]
    if probe not in BASELINE_PROBES or (probe == "unmeasured") == red:
        raise ValueError("Invalid V2 patch diagnostic for the recorded witness")
    return {
        "authored": recording["first_write_step"] is not None, "observed_green": recording["green"],
        "stable_parent_red": red, "red_to_green": green,
        "upstream_compatible": audited["stable_oracle_green"] if red else None,
        "v2_patch_outcome": probe,
        **{k: recording[k] for k in ("first_write_step", "red_step", "first_edit_step", "first_green_step")},
    }


def trial(folder, arm, audit=None):
    result = read(folder / "result.json")
    turns = analysis.read_trace(folder / "trajectory.jsonl")[1:-1]
    cost = result["summary"]
    if result["arm"] != arm or result["case"] != folder.name or len(turns) != cost["turns"]:
        raise ValueError(f"Wrong trial identity or length in {folder}")
    public = sandbox.green(result["judge"]["public"])
    hidden = sandbox.green(result["judge"]["hidden"])
    patch = (folder / "submission.patch").read_bytes()
    if experiment.digest(patch) != result["submission_sha256"] or result["judge"]["resolved"] != (public and hidden):
        raise ValueError(f"Inconsistent submission or verdict in {folder}")
    valid = bool(patch) and public
    row = {
        "case": folder.name, "resolved": public and hidden, "hidden": hidden, "public": public,
        "nonempty": bool(patch), "valid": valid, "public_only": valid and not hidden,
        "stop": cost["status"], **{k: cost[k] for k in COSTS},
        "first_edit_step": next((t["step"] for t in turns if t.get("meta", {}).get("source_edited")), None),
    }
    if arm == TREATMENT:
        if not audit or not audit["passed"] or audit["case"] != folder.name:
            raise ValueError(f"Missing independent replay for {folder}")
        if audit["result_sha256"] != experiment.digest((folder / "result.json").read_bytes()):
            raise ValueError(f"Trial changed since audit in {folder}")
        row.update(witness(result["behavior"], audit["own_test"]))
        row["green_hidden_gap"] = row["red_to_green"] and not hidden
        row["draft_outcomes"] = dict(Counter(t["meta"]["behavior_red"]["reason"] for t in turns
                                              if "behavior_red" in t.get("meta", {})))
    else:
        authored = [t["step"] for t in turns if t["ok"] and t["action"].get("tool") == "write"
                    and str(t["action"].get("path", "")).startswith("tests/test_agent_")]
        row.update(authored=bool(authored), first_write_step=next(iter(authored), None),
                   observed_green=failures_round2.final_selftest_passed(turns),
                   **dict.fromkeys(WITNESS))
    row["outcome"] = outcome(row)
    return row


def summarize(rows):
    return {
        "n": len(rows), **{m: sum(r[m] for r in rows) for m in (*METRICS, "observed_green")},
        **{k: (None if all(r[k] is None for r in rows) else sum(bool(r[k]) for r in rows)) for k in WITNESS},
        "green_hidden_gap_cases": [r["case"] for r in rows if r["green_hidden_gap"]],
        "green_hidden_gap_upstream_compatible": [r["case"] for r in rows if r["green_hidden_gap"] and r["upstream_compatible"]],
        "mean": {k: mean(r[k] for r in rows) for k in COSTS},
        "total": {k: sum(r[k] for r in rows) for k in COSTS},
        "stop": dict(Counter(r["stop"] for r in rows)),
        "edited_cases": sum(r["first_edit_step"] is not None for r in rows),
        "draft_outcomes": dict(sum((Counter(r.get("draft_outcomes", {})) for r in rows), Counter())),
        "outcomes": dict(Counter(r["outcome"] for r in rows)),
    }


def compare(left, right):
    a = {r["case"]: r for r in left}
    b = {r["case"]: r for r in right}
    if not a or set(a) != set(b) or len(a) != len(left) or len(b) != len(right):
        raise ValueError("Missing or duplicate paired submissions")
    metrics = {}
    for key in METRICS:
        gains = sorted(c for c in a if not a[c][key] and b[c][key])
        losses = sorted(c for c in a if a[c][key] and not b[c][key])
        metrics[key] = {"gains": gains, "losses": losses, "delta_pp": 100 * (len(gains)-len(losses))/len(a)}
    target = {k: [] for k in OUTCOMES}
    probes = {k: [] for k in BASELINE_PROBES}
    discriminating = []
    for c in sorted(a):
        if a[c]["public_only"]:
            target[outcome(b[c])].append(c)
            probes[b[c]["v2_patch_outcome"]].append(c)
            if b[c]["v2_patch_outcome"] == "stable_behavior_failure" and b[c]["upstream_compatible"]:
                discriminating.append(c)
    return {"metrics": metrics, "mean_delta": {k: mean(b[c][k]-a[c][k] for c in a) for k in COSTS},
            "baseline_public_only": target, "probes_on_baseline_public_only": probes,
            "baseline_fails_upstream_passes": discriminating}


def analyze(out):
    from . import round3
    out = round3.output_dir(out)
    round3.verify_archives()
    spec = read(out / "protocol.json")
    cases = spec["cases"]
    prior = read(BASE / "protocol.json")
    if (spec["arm"] != TREATMENT or spec["baseline_arm"] != BASELINE or cases != prior["cases"] or len(set(cases)) != 25 or len(cases) != 25
            or spec["limits"] != prior["limits"] or spec["model"] != prior["models"]["coder"]):
        raise ValueError("Baseline corpus, budget, or model mismatch")
    audit = read(out / "audit.json")
    controls = read(out / "controls.json")
    fingerprint = experiment.digest((out / "protocol.json").read_bytes())
    if any(d["protocol_sha256"] != fingerprint for d in (audit, controls)):
        raise ValueError("Audit or controls belong to another protocol")
    if not (controls["passed"] and audit["passed"] and audit["complete"] and audit["requests_retokenized"] == audit["requests_reconstructed"] > 0
            and controls["summary"] == {"cases": 25, "verified_pairs": 25, "empty_resolved": 0, "oracle_resolved": 25}):
        raise ValueError("Complete offline audit and external controls required")
    audits = {r["case"]: r for r in audit["cases"]}
    if set(cases) != set(audits) or len(cases) != len(audit["cases"]):
        raise ValueError("Missing or duplicate audited cases")
    trials = {BASELINE: [trial(BASE / BASELINE / c, BASELINE) for c in cases],
              TREATMENT: [trial(out / TREATMENT / c, TREATMENT, audits[c]) for c in cases]}
    return {"protocol_sha256": fingerprint, "arms": {k: summarize(v) for k, v in trials.items()},
            "paired": compare(trials[BASELINE], trials[TREATMENT]), "trials": trials}


def markdown(data, out):
    arms = data["arms"]
    base_link = Path(os.path.relpath(BASE / BASELINE, out)).as_posix()
    lines = ["# Round 3 配对结果", "",
             "同一 14B Coder、25 个父版本，24 步、96,000 累计 token、640 单轮输出。V2-C 使用第二轮已归档答卷。所有题都进入分母。", "",
             "| 配置 | 解决 | 公开通过 | 隐藏通过 | 非空补丁 | 非空且公开通过 | 其中隐藏未过 | 主动交卷 / 步满 / token 满 | 平均步数 | 平均输入 / 输出 token | 平均作答秒 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for k in (BASELINE, TREATMENT):
        s = arms[k]
        stop, m = s["stop"], s["mean"]
        lines.append(f"| {k} | {s['resolved']}/25 | {s['public']} | {s['hidden']} | {s['nonempty']} | {s['valid']} | "
                     f"{s['public_only']} | {stop.get('submitted',0)} / {stop.get('step_limit',0)} / {stop.get('token_limit',0)} | "
                     f"{m['turns']:.2f} | {m['input_tokens']:,.0f} / {m['output_tokens']:,.0f} | {m['seconds']:.2f} |")
    l, r = arms[BASELINE], arms[TREATMENT]
    gap = data["paired"]["baseline_public_only"]
    upstream = (f"{r['upstream_compatible']}/{r['stable_parent_red']} 份锁定测试在历史修复后也稳定通过。"
                if r["stable_parent_red"] else "本轮没有锁定测试可供上游兼容性复核。")
    lines += ["", "## 自写测试与外部行为", "",
              f"V2-C 有 {l['authored']} 题写出自测，{l['observed_green']} 题的最终源码有已记录的自测通过。V2-C 当时未测父版双红，因此其稳定红转绿率缺少可比记录。",
              "", f"V3-C 共 {r['authored']} 题写出测试，{r['stable_parent_red']} 题在干净父版稳定失败并锁定，"
              f"{r['edited_cases']} 题发生过源码编辑，{r['red_to_green']} 题的同一测试在最终源码独立重跑两次通过。"
              f"同时出现自测稳定红转绿与隐藏评测未过的有 {r['green_hidden_gap']} 题。"
              f"{upstream}上游兼容性只在交卷后测量。",
              "", f"基线 {l['public_only']} 份非空、公开通过但隐藏未过的补丁，在 V3-C 中的去向如下。"
              "将该组按原题号追踪可以区分修复题面和失去原有补丁。", "",
              "| V3-C 去向 | 数量 | 题号 |", "| --- | ---: | --- |"]
    for key, label in OUTCOMES.items():
        lines.append(f"| {label} | {len(gap[key])} | {', '.join(gap[key]) or '—'} |")
    lines += ["", "对同一批基线语义漏修题，交卷后另将锁定的 V3 自测放到各自 V2-C 提交上，两次独立执行。"
              "仅重复出现可识别的行为失败归入第一行，收集失败等归入不确定。", "",
              "| 在 V2-C 源码上的观测 | 数量 | 题号 |", "| --- | ---: | --- |"]
    for key, label in BASELINE_PROBES.items():
        ids = data["paired"]["probes_on_baseline_public_only"][key]
        lines.append(f"| {label} | {len(ids)} | {', '.join(ids) or '—'} |")
    discriminating = data["paired"]["baseline_fails_upstream_passes"]
    lines += ["", f"其中 {len(discriminating)} 道题同时满足 V2-C 补丁稳定失败且历史上游修复稳定通过"
              f"（{', '.join(discriminating) or '无'}）。这衡量测试在两个具体实现之间的区分能力。"]
    labels = {"resolved":"解决", "public":"公开通过", "hidden":"隐藏通过", "valid":"非空且公开通过", "nonempty":"非空补丁",
              "public_only":"非空且仅公开通过", "authored":"写出自测"}
    lines += ["", "## 同题变化", "", "| 指标 | 新获题号 | 丢失题号 | 净差（百分点） |", "| --- | --- | --- | ---: |"]
    for key in METRICS:
        effect = data["paired"]["metrics"][key]
        lines.append(f"| {labels[key]} | {', '.join(effect['gains']) or '—'} | {', '.join(effect['losses']) or '—'} | {effect['delta_pp']:+.0f} |")
    lines += ["", "## 逐题对照", "", "题级解决要求实际提交的源码同时通过独立公开与隐藏套件。作答期间的自写测试单列。",
              "", "| 题 | V2-C 裁判 | V3-C 裁判 | V3-C 自测阶段 | 第一次写测 / 锁红 / 源码编辑 / 自测绿步号 | 两轮步数 | V3-C 证据 |",
              "| --- | --- | --- | --- | --- | ---: | --- |"]
    for left, right in zip(data["trials"][BASELINE], data["trials"][TREATMENT]):
        c = left["case"]
        status = ("稳定红转绿" if right["red_to_green"] else "稳定红" if right["stable_parent_red"]
                  else "已写未锁红" if right["authored"] else "未写出")
        steps = " / ".join(str(right.get(k) or "—") for k in ("first_write_step", "red_step", "first_edit_step", "first_green_step"))
        trial_dir = f"{TREATMENT}/{c}"
        lines.append(f"| {c} | [{OUTCOMES[left['outcome']]}]({base_link}/{c}/result.json) | "
                     f"[{OUTCOMES[right['outcome']]}]({trial_dir}/result.json) | {status} | {steps} | "
                     f"{left['turns']} / {right['turns']} | [轨迹]({trial_dir}/trajectory.jsonl) · [测试]({trial_dir}/authored_regression.py) |")
    return "\n".join(lines) + "\n"


def publish(path, text):
    # Replacing the directory entry also keeps pre-existing file links out of historical archives.
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        f.write(text)
    os.replace(f.name, path)


def main():
    from . import round3
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=round3.ROOT / "results/round3")
    out = round3.output_dir(p.parse_args().out)
    data = analyze(out)
    publish(out / "summary.json", json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    page = markdown(data, out)
    publish(out / "analysis.md", page)
    print(page)


if __name__ == "__main__":
    main()
