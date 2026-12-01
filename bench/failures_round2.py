"""Round 2 outcome labels based solely on submitted trial evidence.

One primary label per trial, in judge → submitted source → empty source order.
A label describes an observed symptom. It is not a claim about model reasoning.
"""
import re

from .analysis import _collection_failure, _test_verdict


LABELS = {
    "resolved": "公开冒烟和隐藏回归均通过",
    "collection_failure": "提交后 pytest 在导入或收集阶段报错",
    "public_regression": "父版本已通过的公开冒烟在提交后失败",
    "judge_inconclusive": "裁判未取得可解释的测试结果",
    "selftest_gap": "最终补丁通过自写测试，隐藏用例仍失败",
    "hidden_residual": "提交有源码补丁，公开冒烟通过，隐藏用例仍失败",
    "source_reverted": "轨迹中出现过源码变更，交卷时源码差异为空",
    "anchor_rejected": "源码替换片段无法唯一匹配，最终未留下补丁",
    "source_edit_rejected": "尝试修改源码但工具拒绝，最终未留下补丁",
    "repeated_lookup": "最后两次实质操作重复同一查询，最终无补丁",
    "invalid_actions": "最后两次实质操作均被工具拒绝，最终无补丁",
    "search_without_read": "未直接读取到包源码，最终无补丁",
    "multi_file_read": "直接查阅至少三个源码文件，最终无补丁",
    "read_without_patch": "已直接读取包源码，最终无补丁",
}
LOOKUP = {"files", "search", "map", "read"}


def collection_stopped(run, submitted):
    if _collection_failure(run, submitted):
        return True
    if run["code"] not in (2, 4):
        return False
    return bool(re.search(r"(?m)(?:^_+ ERROR collecting |^.*Error while loading conftest|"
                          r"\berrors? during collection\b)", run.get("output", "")))


def final_selftest_passed(turns):
    authored = set()
    passed = False
    for turn in turns:
        a, m = turn["action"], turn["meta"]
        tool, path = a.get("tool"), a.get("path")
        if tool == "edit" and isinstance(path, str) and path.startswith("src/"):
            # V2 may apply the edit and fail its attached smoke in the same turn.
            if m.get("source_edited") or m.get("edit") or turn["ok"]:
                passed = False
        elif tool == "write" and turn["ok"] and isinstance(path, str) and path.startswith("tests/test_agent_"):
            authored.add(path)
            passed = False
        elif tool == "test":
            target = a.get("target")
            if isinstance(target, str) and target.partition("::")[0] in authored:
                passed = (m.get("test", {}).get("code") == 0 and
                          bool(re.search(r"\b[1-9]\d* passed\b", turn["observation"])))
    return passed


def classify(turns, result, nonempty):
    """Accept iterable of turn events, trial result dict and bool(submission.patch)."""
    judge = result["judge"]
    if judge["resolved"]:
        return "resolved"
    public, hidden = judge["public"], judge["hidden"]
    submitted = result["summary"]["changed_paths"]
    if collection_stopped(public, submitted) or collection_stopped(hidden, submitted):
        return "collection_failure"
    public_state, hidden_state = _test_verdict(public), _test_verdict(hidden)
    if public_state == "fail":
        return "public_regression"
    if public_state != "pass" or hidden_state != "fail":
        return "judge_inconclusive"

    turns = list(turns)
    if nonempty:
        return "selftest_gap" if final_selftest_passed(turns) else "hidden_residual"
    if any(t["meta"].get("changed_paths") for t in turns):
        return "source_reverted"

    rejected, read = [], set()
    for t in turns:
        a, m = t["action"], t["meta"]
        path = a.get("path")
        if not isinstance(path, str) or not path.startswith("src/"):
            continue
        if a.get("tool") == "read" and m.get("read_range") and re.search(r"(?m)^\d+\|", t["observation"]):
            read.add(path)
        if a.get("tool") == "edit" and not t["ok"] and not m.get("edit"):
            rejected.append(t)
    if any("edit_diagnostic" in t["meta"] or "must match exactly once" in t["observation"]
           for t in rejected):
        return "anchor_rejected"
    if rejected:
        return "source_edit_rejected"

    # finish calls can be rejected simply because a diff is empty; they add no search evidence.
    tail = [t for t in turns if t["action"].get("tool") != "finish"][-2:]
    if len(tail) == 2:
        first, last = tail
        if last["action"].get("tool") in LOOKUP and first["action"] == last["action"]:
            return "repeated_lookup"
        if all(not t["ok"] and t["observation"].startswith("Tool error") for t in tail):
            return "invalid_actions"
    if not read:
        return "search_without_read"
    return "multi_file_read" if len(read) >= 3 else "read_without_patch"
