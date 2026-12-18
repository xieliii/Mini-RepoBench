"""Exercise the test-first tool protocol against real, isolated pytest processes."""
import json
from pathlib import Path

import pytest

from bench import harness_v3 as v3
from bench.sandbox import Workspace


@pytest.fixture
def work(tmp_path):
    (tmp_path / "src/example").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "src/example/__init__.py").write_text("def label():\n    return 'old'\n")
    (tmp_path / "tests/test_public.py").write_text("from example import label\n\ndef test_type():\n    assert isinstance(label(), str)\n")
    return Workspace(tmp_path, source_dirs=["src/example"],
                     python=Path(__file__).resolve().parents[1] / ".cache/venv/bin/python",
                     public_target="tests/test_public.py")


TEST = "from example import label\n\ndef test_label():\n    assert label() == 'new'\n"
SOURCE = "src/example/__init__.py"


def action(tools, step, tool, **fields):
    return tools.step(json.dumps({"tool": tool, **fields}), step, 24 - step)


def test_same_authored_test_red_on_parent_green_on_correct_repair(work):
    tools = v3.Tools(work, "label() should return 'new'")
    action(tools, 1, "read", path=SOURCE)
    _, _, ok, meta, _ = action(tools, 2, "write", path=v3.TEST_PATH, text=TEST)
    assert ok and len(meta["behavior_red"]["runs"]) == 2 and tools.behavior()["red"]
    assert tools.behavior()["red_nodes"] == [v3.TEST_PATH + "::test_label"]
    _, _, ok, meta, _ = action(tools, 3, "edit", path=SOURCE, old="'old'", new="'new'")
    assert ok and meta["gate"]["behavior_green"]["accepted"]
    assert tools.behavior()["green"]
    assert action(tools, 4, "finish")[-1] == "submitted"
    assert work.changes() == {SOURCE: "def label():\n    return 'new'\n"}


@pytest.mark.parametrize("bad", [
    "from example import label\n\ndef test_existing():\n    assert label() == 'old'\n",
    "from example import label\n\ndef test_missing(missing_fixture):\n    assert label() == 'new'\n",
    "from example import missing\n\ndef test_typo():\n    assert missing() == 'new'\n",
    "from example import label\n\ndef test_typo():\n    assert label.typo == 2\n",
    "from example import label\n\ndef test_fake():\n    assert False\n",
    "import example\n\ndef test_unrelated():\n    value = 'ignored'\n    assert value == 'other'\n",
    "import pytest\nfrom example import label\n\n@pytest.mark.xfail\ndef test_skip():\n    assert label() == 'new'\n",
    "from example import label\n\n@\ndef test_broken():\n    assert label()\n",
])
def test_invalid_red_cannot_unlock_edits_or_finish(work, bad):
    tools = v3.Tools(work, "label should return 'new'")
    _, _, ok, meta, _ = action(tools, 1, "write", path=v3.TEST_PATH, text=bad)
    assert not ok and not meta["behavior_red"]["accepted"]
    assert work.read(v3.TEST_PATH) == bad and tools.behavior()["first_write_step"] == 1
    for step, (tool, fields) in enumerate([
        ("edit", {"path": SOURCE, "old": "old", "new": "new"}),
        ("write", {"path": SOURCE, "text": "oops"}),
        ("write", {"path": "tests/test_agent_other.py", "text": TEST}),
        ("finish", {}),
    ], 2):
        _, _, ok, _, status = action(tools, step, tool, **fields)
        assert not ok and status == "continue"
    assert not work.changes() and not tools.behavior()["red"]


def test_editing_draft_can_establish_red_then_assertions_are_locked(work):
    tools = v3.Tools(work, "label should return 'new'")
    action(tools, 1, "write", path=v3.TEST_PATH, text=TEST.replace("'new'", "'old'"))
    _, _, ok, _, _ = action(tools, 2, "edit", path=v3.TEST_PATH, old="'old'", new="'new'")
    assert ok and tools.behavior()["red_step"] == 2
    for op, args in (("edit", {"old": "'new'", "new": "'old'"}), ("write", {"text": ""})):
        assert not action(tools, 3, op, path=v3.TEST_PATH, **args)[2]
    assert work.read(v3.TEST_PATH) == TEST
    action(tools, 4, "read", path=SOURCE)
    _, obs, ok, info, _ = action(tools, 5, "edit", path=SOURCE, old="'old'", new="'still wrong'")
    assert not ok and info["gate"]["public_passed"] and not info["gate"]["behavior_green"]["accepted"]
    assert "Frozen regression" in obs and "still wrong" in obs
    assert action(tools, 6, "finish")[-1] == "continue"
    action(tools, 7, "edit", path=SOURCE, old="'still wrong'", new="'new'")
    assert action(tools, 8, "finish")[-1] == "submitted"
    assert tools.behavior()["first_edit_step"] == 5 and tools.behavior()["first_green_step"] == 7


def test_target_exception_from_test_body_qualifies_but_unstable_signatures_do_not(work, monkeypatch):
    (work.root / SOURCE).write_text("def label():\n    raise ValueError('unsupported')\n")
    tools = v3.Tools(work, "label should return 'new'")
    action(tools, 1, "write", path=v3.TEST_PATH, text=TEST)
    assert tools.red["signatures"] == [[v3.TEST_PATH + "::test_label", "ValueError", SOURCE, 2]]
    runs = list(tools.red["runs"])
    runs[1] = {**runs[1], "output": runs[1]["output"].replace("ValueError", "TypeError")}
    # Reuse actual sandbox evidence with a different failure type on the repeat.
    work._path(v3.TEST_PATH).unlink()
    other = v3.Tools(work, "label should return 'new'")
    monkeypatch.setattr(other, "_parent_test", lambda: runs.pop(0))
    assert not action(other, 1, "write", path=v3.TEST_PATH, text=TEST)[2]
    assert not other.behavior()["red"]


def test_all_original_red_nodes_must_turn_green_and_skip_is_rejected(work):
    tools = v3.Tools(work, "label should return 'new'")
    test = ("import pytest\nfrom example import label\n"
            "\ndef test_ok():\n    assert callable(label)\n"
            "\ndef test_problem():\n    assert label() == 'new'\n")
    action(tools, 1, "write", path=v3.TEST_PATH, text=test)
    assert tools.red["total"] == 2 and tools.red["nodes"] == [v3.TEST_PATH + "::test_problem"]
    action(tools, 2, "read", path=SOURCE)
    _, _, ok, gate, _ = action(tools, 3, "edit", path=SOURCE, old="return 'old'",
                                new="import pytest\n    pytest.skip('none')")
    assert not ok and not gate["gate"]["behavior_green"]["accepted"]
    _, _, ok, gate, _ = action(tools, 4, "edit", path=SOURCE, old="import pytest\n    pytest.skip('none')",
                                new="return 'new'")
    assert ok
    g = gate["gate"]["behavior_green"]
    assert [run["counts"] for run in g["runs"]] == [{"passed": 2}, {"passed": 1}]
    _, _, _, final, status = action(tools, 5, "finish")
    assert status == "submitted" and final["gate"]["behavior_green"]["cached"]
