import unittest
import tools


class KbFocus(unittest.TestCase):
    """長いチャンクを先頭から切らず、問いに近い行を残す。"""

    def chunk(self):
        head = "# AIエージェントの作り方\n\nこの文書は…"
        filler = [f"- [2026年] 関係のない事実その{i}。" + "あ" * 80 for i in range(30)]
        fact = "- [2026年] Strands HarnessとHarness SDKの公式Rust版がv0.1.0の開発者プレビューで出た。"
        return "\n".join([head, *filler, fact, *filler[:5]])

    def test_short_text_is_untouched(self):
        self.assertEqual(tools._focus("短い", "Rust"), "短い")

    def test_keeps_matching_line_beyond_limit(self):
        text = self.chunk()
        self.assertGreater(text.find("Rust版"), tools.KB_TEXT_LIMIT)
        out = tools._focus(text, "StrandsのRust版ってもう使える？")
        self.assertLessEqual(len(out), tools.KB_TEXT_LIMIT + 20)
        self.assertIn("Rust版がv0.1.0の開発者プレビュー", out)
        self.assertTrue(out.startswith("# AIエージェントの作り方"))

    def test_kb_passes_focused_text(self):
        text = self.chunk()
        data = {"retrievalResults": [{"metadata": {"year": 2026}, "content": {"text": text}}]}
        orig = tools._call
        tools._call = lambda name, args: data
        try:
            rows = tools._kb("kb", "Rust版 使える")
        finally:
            tools._call = orig
        self.assertIn("開発者プレビュー", rows[0]["text"])


if __name__ == "__main__":
    unittest.main()
