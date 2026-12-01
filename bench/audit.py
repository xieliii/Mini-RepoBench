"""Verify paired trajectories, reconstruct model inputs and independently rejudge source edits."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from . import corpus, experiment, harness, model, sandbox


ROOT = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text())


def checksum(data):
    return sha256(data).hexdigest()


def result_signature(judged):
    return (judged["resolved"], *[(judged[name]["code"], judged[name]["counts"])
                                  for name in ("public", "hidden")])


def tokenizer_counter():
    """Use only the pinned local tokenizer/chat template, without initializing model weights."""
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(str(model.weights()), local_files_only=True, trust_remote_code=False)

    def count(messages):
        prompt = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        return len(tok.encode(prompt, add_special_tokens=False))
    return count


def check_public_brief(case):
    # Behavioral descriptions may mention public API names. Private selectors, patches and revision keys stay outside.
    private = [case["commit"][:7], case["parent"][:7], case["patch_dir"], "diff --git ", "@@ -",
               *case["test_files"], *case["hidden_nodes"]]
    require(not any(s in case["prompt"] for s in private), "Private identifiers in a task brief")
    require(case["public_nodes"] == corpus.PUBLIC[case["project"]], "Case-specific public smoke")
    require(not set(case["public_nodes"]).intersection(case["hidden_nodes"]), "Hidden selector in public smoke")


def check_protocol(spec, cases):
    for case in cases:
        check_public_brief(case)
    require(spec["cases"] == [c["id"] for c in cases], "Different corpus or ordering")
    require(25 <= len(cases) <= 30 and len(set(spec["cases"])) == len(cases), "Invalid corpus")
    require(spec["group_order"] == list(experiment.GROUPS), "Different group sequence")
    require(spec["limits"] == experiment.LIMITS, "Different budget")
    require((spec["model"], spec["revision"], spec["weights_sha256"], spec["decoding"]) ==
            (model.REPO, model.REVISION, model.WEIGHTS_SHA256, "greedy"), "Different model protocol")
    require(spec["case_digest"] == checksum(json.dumps(cases, sort_keys=True).encode()), "Case manifest mismatch")
    required = {"bench/corpus.py", "bench/experiment.py", "bench/harness.py", "bench/model.py", "bench/sandbox.py",
                "scripts/inference-requirements.txt"}
    require(required.issubset(spec["sources"]), "Missing protocol source fingerprints")
    for path, digest in spec["sources"].items():
        source = (ROOT / path).resolve()
        require(source.is_relative_to(ROOT) and checksum(source.read_bytes()) == digest,
                f"Protocol dependency changed: {path}")


def check_initial(messages, case, group, limit, workspace=None):
    issue = f"Project {case['project']}. Package source {case['src_root']}.\n{case['prompt']}"
    if workspace is not None:
        tools = harness.Tools(workspace, issue, group)
        expected = tools.initial_messages()
    else:
        # The light audit can reconstruct instructions and public issue; AST symbol coordinates need the parent.
        system = harness.TOOLS + (harness.MAP_TOOLS if group in "BC" else "")
        system += harness.GATE_INSTRUCTIONS if group == "C" else ""
        user = harness.HEADER + issue
        if group in "BC":
            marker = "\n\nRelevant AST definitions (ranked by words in the issue):\n"
            intro, sep, symbols = messages[1]["content"].partition(marker)
            require(bool(sep) and intro == user and bool(symbols), "Missing public AST context")
            prefix = re.escape(case["src_root"]) + r"/[\w./-]+\.py"
            if symbols.startswith("Modules: "):
                entries = symbols[len("Modules: "):].split(", ")
                require(len(entries) <= 15 and all(re.fullmatch(prefix, p) for p in entries), "Unexpected AST modules")
            else:
                entries = symbols.splitlines()
                pat = prefix + r":\d+-\d+ (?:<module>|[\w.]+)"
                require(len(entries) <= 15 and all(re.fullmatch(pat, p) for p in entries), "Unexpected AST entries")
            user += marker + symbols
        expected = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        tools = None
    expected[0]["content"] += f" You have at most {limit} actions. Each JSON reply uses one action."
    require(messages == expected, "Unexpected initial model context")
    return tools


def check_patch(patch, paths, src_root):
    """Harness can modify only existing UTF-8 Python source files with exact fragment edits."""
    files = []
    for line in patch.decode().splitlines():
        if line.startswith("diff --git "):
            header = re.fullmatch(r"diff --git a/(.+) b/\1", line)
            require(header, "Unexpected patch header")
            name = header.group(1)
            require(name.startswith(src_root + "/") and name.endswith(".py") and
                    not set(name.split("/")) & {"", ".", "..", ".git"}, "Patch escaped source scope")
            files.append(name)
    require(sorted(files) == paths and (bool(patch) == bool(files)), "Patch and recorded changed paths differ")


def check_turns(events, case, group, limits, summary, patch, *, counter=None, workspace=None):
    """Replay public tool actions before trusting the material subsequently graded by the judge."""
    start, *turns, end = events
    require(start["event"] == "init" and start["group"] == group and start["limits"] == limits, "Init/config")
    require(end == {"event": "finish", **summary}, "Finish differs from result")
    require(all(t["event"] == "turn" for t in turns) and
            2 <= len(turns) == summary["turns"] <= limits["max_steps"], "Incomplete trajectory")
    messages = list(start["messages"])
    tools = check_initial(messages, case, group, limits["max_steps"], workspace)
    total_in = total_out = reflections = gates = 0
    for index, turn in enumerate(turns, 1):
        require(turn["step"] == index, "Turn order")
        in_used, out_used, meta = turn["input_tokens"], turn["output_tokens"], turn["meta"]
        if counter is not None:
            require(counter(messages) == in_used, f"Re-tokenized input differs on turn {index}")
        require(in_used == meta["counted_input"] and in_used > 0, "Preflight/input mismatch")
        cap = min(limits["max_output"], limits["token_budget"] - total_in - total_out - in_used)
        require(0 <= out_used <= cap == meta["output_cap"], "Output exceeds available budget or cap mismatch")
        total_in += in_used
        total_out += out_used
        raw = turn["assistant"]
        try:
            action = harness.parse_action(raw)
        except (ValueError, KeyError, TypeError):
            action = {}
        require(action == turn["action"], "Logged action differs from assistant message")
        changed = meta["changed_paths"]
        require(all(p.startswith(case["src_root"] + "/") and p.endswith(".py") for p in changed), "Edit scope")
        require(not meta["reflection"] or group == "C", "Unexpected reflection")
        require("gate" not in meta or (group == "C" and action.get("tool") == "finish"), "Unexpected gate")
        require(action.get("tool") != "map" or group != "A" or not turn["ok"], "Baseline given AST map")
        reflections += bool(meta["reflection"])
        gates += "gate" in meta
        suffix = f"\n[{limits['max_steps'] - index} actions remaining]"
        require(turn["observation"].endswith(suffix), "Remaining-step observation")
        if workspace is not None:
            replay_action, observed, ok, details, status = tools.step(raw)
            require(replay_action == action and ok == turn["ok"] and sorted(workspace.changes()) == changed,
                    f"Public tool replay disagrees at turn {index}")
            require(details["reflection"] == meta["reflection"], "Reflection replay differs")
            if "gate" in details:
                new, old = details["gate"], meta["gate"]
                require(all(new[k] == old[k] for k in ("diff", "counts", "code", "passed")), "Gate replay differs")
            elif "test" in details:
                new, old = details["test"], meta["test"]
                require((new["code"], new["target"]) == (old["code"], old["target"]), "Public pytest replay differs")
            else:
                require("test" not in meta and "gate" not in meta and turn["observation"] == observed + suffix,
                        f"Observation differs from public snapshot at turn {index}")
            require(status != "submitted" or index == len(turns), "Model called after submission")
            if index == len(turns):
                require((status == "submitted") == (summary["status"] == "submitted"), "Ending status disagrees")
        messages += [{"role": "assistant", "content": raw}, {"role": "user", "content": turn["observation"]}]
    require(summary["status"] in ("step_limit", "token_limit", "submitted"), "Unfinished backend")
    if summary["status"] == "step_limit":
        require(len(turns) == limits["max_steps"], "Stopped before step bound")
    if summary["status"] == "token_limit" and counter is not None:
        require(total_in + total_out + counter(messages) >= limits["token_budget"], "Stopped before token bound")
    if summary["status"] == "submitted":
        require(turns[-1]["action"].get("tool") == "finish" and turns[-1]["ok"], "Invalid submission")
    require((summary["reflection_count"], summary["gate_checks"]) == (reflections, gates), "Mechanism counts")
    require((total_in, total_out, total_in + total_out) ==
            (summary["input_tokens"], summary["output_tokens"], summary["tokens"]), "Usage totals")
    require(summary["changed_paths"] == turns[-1]["meta"]["changed_paths"], "Final changed paths")
    check_patch(patch, summary["changed_paths"], case["src_root"])
    if workspace is not None:
        require(workspace.diff().encode() == patch, "Replay of raw assistant edits differs from deposited patch")
    return len(turns)


def audit(output, rejudge=True, counter=None):
    spec = read(output / "protocol.json")
    cases = corpus.cases()
    check_protocol(spec, cases)
    trials = requests = 0
    for case in cases:
        oracles = spec["patch_digests"][case["id"]]
        require(set(oracles) == {"tests.patch", "source.patch"}, "Missing oracle fingerprints")
        for path, digest in oracles.items():
            require(checksum((ROOT / case["patch_dir"] / path).read_bytes()) == digest,
                    f"Changed oracle {case['id']}/{path}")
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "parent"
            if rejudge:
                corpus.snapshot(case, parent)
            for group in spec["group_order"]:
                folder = output / group / case["id"]
                trace = (folder / "trajectory.jsonl").read_bytes()
                patch = (folder / "submission.patch").read_bytes()
                result = read(folder / "result.json")
                tag = f"{group}/{case['id']}"
                require((result["case"], result["group"]) == (case["id"], group), tag)
                require(result["trajectory_sha256"] == checksum(trace), tag + " trace")
                require(result["submission_sha256"] == checksum(patch), tag + " patch")
                events = [json.loads(line) for line in trace.splitlines()]
                try:
                    args = (events, case, group, spec["limits"], result["summary"], patch)
                    require(result["judge"]["resolved"] == all(sandbox.green(result["judge"][key]) for key in
                                                               ("public", "hidden")), "Recorded judge verdict")
                    if rejudge:
                        with sandbox.workspace(parent, source_dirs=[case["src_root"]], python=corpus.python(),
                                               public_target=case["public_nodes"]) as ws:
                            requests += check_turns(*args, counter=counter, workspace=ws)
                            changes = ws.changes()
                        judged = sandbox.judge(parent, changes=changes, source_dirs=[case["src_root"]],
                                               python=corpus.python(), public_target=case["public_nodes"],
                                               hidden_target=case["hidden_nodes"],
                                               test_patch=ROOT / case["patch_dir"] / "tests.patch")
                        require(result_signature(judged) == result_signature(result["judge"]), "Rejudgment differs")
                    else:
                        requests += check_turns(*args, counter=counter)
                except (ValueError, KeyError, TypeError, IndexError) as exc:
                    raise ValueError(f"{tag}: {exc}") from exc
                trials += 1
    return {"paired_cases": len(cases), "traces_verified": trials, "requests_reconstructed": requests,
            "requests_retokenized": requests if counter is not None else 0,
            "submissions_rejudged": trials if rejudge else 0}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--logs-only", action="store_true", help="Skip upstream checkout, public tool replay and pytest")
    p.add_argument("--check-tokens", action="store_true", help="Retokenize each input using cached model tokenizer")
    a = p.parse_args()
    print(json.dumps(audit(a.out, not a.logs_only, tokenizer_counter() if a.check_tokens else None)))


if __name__ == "__main__":
    main()
