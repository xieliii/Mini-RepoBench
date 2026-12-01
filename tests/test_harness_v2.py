"""Protocol, edit diagnostics and historical-interpreter gate on synthetic source only."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from bench import harness_v2 as v2
from bench.sandbox import Workspace


class HarnessV2Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "repo"
        (self.root / "src").mkdir(parents=True)
        (self.root / "tests").mkdir()
        self.path = "src/example.py"
        (self.root / self.path).write_text(
            "def choose(sample):\n"
            "    if sample.active and sample.valid:\n"
            "        return False\n"
            "    if sample.visible:\n"
            "        return False\n"
            "    return True\n")
        (self.root / "tests/test_sample.py").write_text("from example import choose\n\n"
            "def test_callable():\n    assert callable(choose)\n")
        python = Path(__file__).resolve().parents[1] / ".cache/venv/bin/python"
        self.ws = Workspace(self.root, python=python if python.exists() else sys.executable,
                            public_target="tests/test_sample.py")

    def send(self, tools, step, tool, remaining=None, **kwargs):
        return tools.step(json.dumps({"tool":tool, **kwargs}), step, 24-step if remaining is None else remaining)

    def test_first_edit_inspects_real_numbered_source_and_second_applies(self):
        for group, features in (("A", None), ("B", None), ("C", "edit_gate")):
            tools = v2.Tools(self.ws, "choose behavior", group, features=features)
            previous = self.ws.read(self.path)
            value = f"        return {group!r}"
            edit = dict(path=self.path, start_line=5, end_line=5, new=value)
            _, obs, ok, meta, _ = self.send(tools, 1, "edit", **edit)
            self.assertFalse(ok or meta["source_edited"])
            self.assertEqual(meta["inspection_recovery"]["requested_range"], [5,5])
            self.assertEqual(meta["inspection_recovery"]["read_range"], [1,6])
            self.assertIn("5|" + previous.splitlines()[4], obs)
            self.assertEqual(self.ws.read(self.path), previous)
            _, _, ok, meta, _ = self.send(tools, 2, "edit", **edit)
            self.assertTrue(ok and meta["source_edited"])
            self.assertEqual(self.ws.read(self.path).splitlines()[4], value)

    def test_first_edit_invalid_range_cannot_authorize_future_edits(self):
        tools = v2.Tools(self.ws, "choose behavior", "B")
        _, _, ok, meta, _ = self.send(tools, 1, "edit", path=self.path, start_line=400, new="x")
        self.assertFalse(ok or tools.inspected or meta["source_edited"])
        _, obs, _, meta, _ = self.send(tools, 2, "edit", path=self.path, old="if sample.visible:", new="pass")
        self.assertEqual(meta["inspection_recovery"]["requested_range"], [4,4])
        self.assertIn("4|    if sample.visible:", obs)

    def test_duplicate_fragment_and_inclusive_scope(self):
        tools = v2.Tools(self.ws, "Missing value", "A")
        self.send(tools, 1, "read", path=self.path)
        _, obs, ok, meta, _ = self.send(tools, 2, "edit", path=self.path, old="return False", new="return True")
        self.assertFalse(ok)
        self.assertEqual(meta["edit_diagnostic"]["all_hit_lines"], [3,5])
        self.assertIn("entire file: 3,5", obs)
        _, _, ok, meta, _ = self.send(tools, 3, "edit", path=self.path, start_line=5, end_line=5,
                                      old="return False", new="return True")
        self.assertTrue(ok and meta["source_edited"])
        _, obs, ok, _, _ = self.send(tools, 4, "edit", path=self.path, start_line=2, start=3, new="oops")
        self.assertFalse(ok)
        self.assertIn("Conflicting",obs)
        self.assertEqual(self.ws.read(self.path).count("return False"),1)

    def test_closest_escaped_line_and_reflection(self):
        tools = v2.Tools(self.ws, "Missing value", "C", features="reflection_only")
        self.send(tools, 1, "read", path=self.path)
        action = dict(path=self.path, old="if\\tsample.active and sample.valid", new="unused")
        for i in (2,3):
            _, obs, ok, meta, _ = self.send(tools,i,"edit",**action)
        self.assertFalse(ok)
        self.assertEqual(meta["edit_diagnostic"]["anchors"][0],2)
        self.assertIn('exact line JSON: "    if sample.active', obs)
        self.assertTrue(meta["reflection"])
        self.assertIn('"tool": "read"',obs)

    def test_distance_and_unicode_separator_line_numbers(self):
        self.assertEqual(list(v2.levenshtein_scores("kitten", ["sitting", "kittens", "kitten", "", "κitten"])),
                         [3,1,0,6,1])
        p = self.root / self.path
        p.write_text('label = "before\u2028after"\nflag = False\n')
        tools = v2.Tools(self.ws,"flag","B")
        _, obs, ok, _, _ = self.send(tools,1,"read",path=self.path,start=2,lines=1)
        self.assertTrue(ok)
        self.assertIn("2|flag = False",obs)
        self.send(tools,2,"edit",path=self.path,start_line=2,end_line=2,new="flag = True")
        self.assertEqual(p.read_text(), 'label = "before\u2028after"\nflag = True\n')

    def test_ast_inside_method_and_bridges(self):
        groups = [("A",None,False,False,False,False),("B","map_only",True,False,False,False),
                  ("B",None,True,True,False,False),("C","reflection_only",True,True,True,False),
                  ("C",None,True,True,True,True),("C","edit_gate",True,False,True,True)]
        for group, features, hasmap, structured, reflect, guard in groups:
            tools = v2.Tools(self.ws, "sample active valid", group, features=features)
            self.assertEqual((tools.index is not None,tools.structured,tools.reflect,tools.guard),
                             (hasmap,structured,reflect,guard))
            if hasmap and features != "edit_gate":
                self.assertIn("src/example.py:2 choose", tools.index.search("active valid"))
            _, obs, ok, meta, _ = self.send(tools,1,"search",query="choose")
            self.assertTrue(ok)
            if features != "edit_gate":
                self.assertEqual(meta["search"]["scope"],"source")
                self.assertNotIn("tests/test_sample.py",obs)

    def test_gate_on_real_edit_then_single_finish(self):
        tools = v2.Tools(self.ws,"sample valid","C")
        self.send(tools,1,"read",path=self.path)
        _, obs, ok, meta, _ = self.send(tools,2,"edit",path=self.path,start_line=3,end_line=3,new="        return )")
        self.assertFalse(ok)
        self.assertTrue(meta["source_edited"])
        self.assertIn(self.path,meta["gate"]["syntax_errors"])
        self.assertNotEqual(meta["gate"]["code"],0)
        self.assertIn("Fix the first diagnostic",obs)
        _, _, ok, meta, _ = self.send(tools,22,"edit",remaining=2,path=self.path,
                                      start_line=3,end_line=3,new="        return 2")
        self.assertTrue(ok)
        self.assertEqual(meta["gate"]["reasons"],["edit","reserve"])
        self.assertEqual(meta["gate"]["counts"],{"passed":1})
        _, _, ok, meta, status = self.send(tools,23,"finish",remaining=1)
        self.assertTrue(ok and meta["gate"]["cached"])
        self.assertEqual(status,"submitted")

    def test_no_finish_runs_final_guard(self):
        tools = v2.Tools(self.ws,"sample valid","C")
        _, _, _, m, status = self.send(tools,22,"read",remaining=2,path=self.path)
        self.assertEqual(m["gate"]["reasons"],["reserve"])
        self.assertFalse(m["gate"]["passed"])
        _, _, ok, m, status = self.send(tools,24,"read",remaining=0,path=self.path)
        self.assertEqual(m["gate"]["reasons"],["cap"])
        self.assertTrue(m["gate"]["cached"])
        self.assertFalse(ok)
        self.assertEqual(status,"continue")

    def test_run_token_and_messages_reconstruction(self):
        class Backend:
            seen = []
            @staticmethod
            def count(messages):
                return 100
            @classmethod
            def decide(cls,messages,max_tokens):
                cls.seen.append([dict(m) for m in messages])
                raw = json.dumps({"tool":"read","path":"src/example.py"}) if len(cls.seen)==1 else '{"tool":"finish"}'
                return {"text":raw,"input_tokens":100,"output_tokens":8}
        trace = self.root.parent / "trial.jsonl"
        result = v2.run(self.ws,"sample valid","B",trace,features="map_only",backend=Backend)
        init, first, last, end = map(json.loads,trace.read_text().splitlines())
        self.assertEqual(result["tokens"],216)
        self.assertEqual(init["limits"],v2.LIMITS)
        self.assertEqual(init["messages"]+[{"role":"assistant","content":first["assistant"]},
                                           {"role":"user","content":first["observation"]}],Backend.seen[1])
        self.assertEqual(result["status"],"submitted")


if __name__ == "__main__":
    unittest.main()
