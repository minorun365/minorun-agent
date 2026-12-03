"""1回の質問のツール回数の上限（MAX_TOOL_CALLS）。下調べで上限を使い切っても、頼まれたスライド作成は止めない（12/3）。"""
import unittest
from types import SimpleNamespace

import app
import tools


def call(name):
    ev = SimpleNamespace(tool_use={"name": name}, cancel_tool=None)
    app.ToolLimit().check(ev)
    return ev.cancel_tool


class ToolLimitTests(unittest.TestCase):
    def setUp(self):
        tools.Turn.current = tools.Turn()
        self.addCleanup(setattr, tools.Turn, "current", None)

    def test_research_tools_are_capped(self):
        for _ in range(app.MAX_TOOL_CALLS):
            self.assertIsNone(call("search_2026"))
        self.assertTrue(call("search_web"))

    def test_make_slides_runs_after_the_cap(self):
        for _ in range(app.MAX_TOOL_CALLS):
            call("search_2026")
        self.assertIsNone(call("make_slides"))
        self.assertEqual(tools.Turn.current.tools_used[-1], "make_slides")


if __name__ == "__main__":
    unittest.main()
