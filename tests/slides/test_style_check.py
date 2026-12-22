"""スライドの言い回しと箇条書き・表の偏りの検査（2026-12-04。本人のスライド検査から写した規則）。

実行：cd slides && SLIDES_BUCKET=x uv run -q --with-requirements requirements.txt python -m unittest discover -s ../tests/slides -t ../tests/slides
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
import style_check  # noqa: E402

COVER = "<!-- _class: top -->\n\n## AWSブログを読む\n\n# 題"
CROSS = "<!-- _class: crosshead -->\n\n# もっと楽に、<br>作れないの？"


def deck(*pages):
    return "\n\n---\n\n".join(pages)


class Shape(unittest.TestCase):
    def test_bullets_in_a_row(self):
        out = style_check.check(deck(COVER, "# A\n\nリード\n\n- 1\n- 2", "# B\n\nリード\n\n| a | b |\n|---|---|\n| 1 | 2 |",
                                     "# C\n\n<div class=\"steps\"><div><b>01</b><span>x</span></div></div>"))
        msgs = " ".join(o["msg"] for o in out)
        self.assertIn("続いている", msgs)
        self.assertIn("本文 3 枚中 2 枚", msgs)

    def test_varied_deck_passes(self):
        forms = ['<div class="flow"><div><b>x</b></div></div>', '<div class="steps"><div><b>01</b></div></div>',
                 '<img class="fig" src="fig/a.png">', '<p class="point"><mark>結論</mark></p>']
        pages = [COVER, CROSS] + [f"# 見出し{i}\n\nリード\n\n{forms[i % 4]}" for i in range(8)]
        pages.insert(4, "# 箇条\n\nリード\n\n- 1\n- 2\n- 3")
        self.assertEqual(style_check.check(deck(*pages)), [])


    def test_flow_skew(self):
        # 2割の規則で箇条書きを減らしたら、流れのカードが本文13枚中7枚に寄った（EBSの作り直し、2026-12-04）
        flow = "# F{}\n\nリード\n\n<div class=\"flow\"><div><b>x</b></div></div>"
        point = "# P{}\n\nリード\n\n<p class=\"point\"><mark>結論</mark></p>"
        pages = [COVER] + [flow.format(i) if i % 2 == 0 else point.format(i) for i in range(6)] + [flow.format(9), flow.format(10)]
        msgs = " ".join(o["msg"] for o in style_check.check(deck(*pages)))
        self.assertIn("流れのカードのスライドが本文 8 枚中 5 枚", msgs)
        self.assertIn("流れのカードのスライドが 8・9 枚目と続いている", msgs)


class Wording(unittest.TestCase):
    def test_patterns(self):
        out = style_check.check(deck(COVER, "# 認証の鍵\n\n大事なのは、設定です。\n\n届いたままの道具を使う"))
        names = {o["msg"].split("]")[0] + "]" for o in out}
        for n in ("[たとえ言葉]", "[キメ構文]", "[〜まま]", "[道具]"):
            self.assertIn(n, names)

    def test_reveal_heading(self):
        # 11/末の EBS の1本の中扉（別セッションの診断。2026-12-04）
        out = style_check.check(deck(COVER, "<!-- _class: crosshead -->\n\n# 答えの部品は<br>すでに手元にあった", "# 問いの裏にある問い\n\nリード"))
        self.assertEqual(sum("[種明かしの見出し]" in o["msg"] for o in out), 2)

    def test_allowed(self):
        # 中扉の問いの読点・公開鍵・「そのまま」は止めない
        out = style_check.check(deck(COVER, CROSS, "# 公開鍵暗号\n\nリード文はそのまま読める"))
        self.assertEqual(out, [])


if __name__ == "__main__":
    unittest.main()
