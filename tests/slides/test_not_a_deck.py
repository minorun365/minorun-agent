"""本文を読めなかった記事で、モデルの説明文がスライドとして公開されないこと（2026-12-03）。

実行：cd slides && SLIDES_BUCKET=x uv run -q --with-requirements requirements.txt python -m unittest discover -s ../tests/slides -t ../tests/slides
"""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
os.environ.setdefault("SLIDES_BUCKET", "test-bucket")
import handler  # noqa: E402
import url_reader  # noqa: E402

# 12/3 に公開されてしまった1本（題は「スライド」、2ページ）の本文
BROKEN = """---
marp: true
theme: minorun-glass
header: 'codezine.jp'
---

前回の出力はスライドではなく、記事の本文が届かなかったことを伝える文章でした。

- 題名
- 掲載先が CodeZine であること

記事本文のテキストを貼ってもらえれば、12〜18枚のスライドを作ります。

---

<!-- _class: end -->

# Thank you!
"""


def good_deck(n=12):
    return "---\nmarp: true\n---\n\n" + "\n\n---\n\n".join(f"# 見出し{i}\n\n本文{i}" for i in range(n)) + "\n\n---\n\n# Thank you!\n"


class EnsureDeckTests(unittest.TestCase):
    def test_explanation_instead_of_slides_is_rejected(self):
        with self.assertRaises(handler.NotADeck):
            handler.ensure_deck(BROKEN)

    def test_sentinel_is_rejected(self):
        with self.assertRaises(handler.NotADeck):
            handler.ensure_deck(handler.deck("NO_ARTICLE", "example.com"))

    def test_normal_deck_passes(self):
        handler.ensure_deck(good_deck())


class TrimPageTests(unittest.TestCase):
    def test_body_after_long_navigation_survives(self):
        nav = "\n".join(f"- [メニュー{i}](/menu/{i})\n\n  ![]()\n" for i in range(600))
        related = "\n".join(f"[![](//cdn/x{i}.png)\n\n関連記事{i}](/article/{i})" for i in range(50))
        body = "\n\n".join(f"講演では、エージェントを業務に根づかせる手順の{i}つ目を説明しました。" * 3 for i in range(20))
        page = "# 題\n\n" + nav + "\n\n" + body + "\n\n" + related
        self.assertGreater(len(page), 12000)
        out = url_reader.trim_page(page)
        self.assertLessEqual(len(out), url_reader.PAGE_KEEP_CHARS + 30)
        self.assertIn("手順の19つ目", out)
        self.assertNotIn("メニュー5", out)

    def test_prose_with_inline_link_is_kept(self):
        line = "詳しくは[公式ブログ](https://example.com)を参照してください。"
        self.assertIn(line, url_reader.trim_page(line))


class HandlerFlowTests(unittest.TestCase):
    def run_job(self, answer):
        calls = []
        with mock.patch.object(handler, "status", side_effect=lambda job, stage, **kw: calls.append((stage, kw))), \
                mock.patch.object(handler, "refund") as refund, \
                mock.patch.object(handler, "publish") as publish, \
                mock.patch.object(handler.turn_wait, "wait_for_slot"), \
                mock.patch.object(handler.harness, "HARNESS_ARN", ""), \
                mock.patch.object(handler, "article_prompt", return_value=("記事", "codezine.jp")), \
                mock.patch.object(handler, "ask_model", return_value=(answer, {"input": 1, "output": 1})), \
                mock.patch.object(handler, "render", return_value={"ng": [], "pages": 2}):
            out = handler.handler({"job": "j1", "url": "https://codezine.jp/article/detail/1"}, None)
        return out, calls, refund, publish

    def test_sentinel_ends_as_error_and_refunds(self):
        out, calls, refund, publish = self.run_job("NO_ARTICLE")
        self.assertEqual(out, {"ok": False, "reason": "not_a_deck"})
        self.assertEqual(calls[-1][0], "error")
        refund.assert_called_once()
        publish.assert_not_called()

    def test_explanation_text_is_not_published(self):
        out, calls, refund, publish = self.run_job("記事の本文が届いていません。本文を貼ってもらえれば作ります。")
        self.assertFalse(out["ok"])
        refund.assert_called_once()
        publish.assert_not_called()


if __name__ == "__main__":
    unittest.main()
