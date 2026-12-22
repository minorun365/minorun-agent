"""調べてまとめるスライドの表紙の出どころの1行とビューアの注記を、材料の出どころで言い分ける（2026-12-03）。

利用者が質問の文面で渡した業務メモから作ったスライドにも「みのるんエージェントが調べてまとめた」と出ていた。
実行：cd slides && SLIDES_BUCKET=x uv run -q --with-requirements requirements.txt python -m unittest discover -s ../tests/slides -t ../tests/slides
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
os.environ.setdefault("SLIDES_BUCKET", "test-bucket")
import handler  # noqa: E402


class TopicBasisTests(unittest.TestCase):
    def tearDown(self):
        handler.KIND["value"], handler.BASIS["value"] = "article", "research"

    def texts(self, basis, sources=()):
        handler.KIND["value"], handler.BASIS["value"] = "topic", basis
        return handler.viewer_texts("題", "u/", list(sources))

    def test_research_keeps_the_researched_byline(self):
        self.assertIs(handler.topic_rules("research"), handler.TOPIC_RULES)
        t = self.texts("research", ["https://example.com/a"])
        self.assertEqual(t["made"], "調べてまとめた")
        self.assertIn("出典", t["footer"])

    def test_given_never_says_researched(self):
        rules = handler.topic_rules("given")
        self.assertIn("## みのるんエージェントで作成", rules)
        self.assertIn("検索で調べていない", rules)
        t = self.texts("given")
        self.assertNotIn("調べ", t["made"] + t["footer"] + t["share"])
        self.assertNotIn('class="src"', t["footer"])

    def test_mixed_says_both(self):
        self.assertIn("## みのるんエージェントがまとめた", handler.topic_rules("mixed"))
        t = self.texts("mixed", ["https://example.com/a"])
        self.assertIn("いただいた内容とWebで調べた内容", t["footer"])
        self.assertIn("出典", t["footer"])


if __name__ == "__main__":
    unittest.main()
