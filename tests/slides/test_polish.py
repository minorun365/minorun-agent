"""slides/polish.py：校正の結果を1枚ずつ受け取り、形が崩れた枚・長くなりすぎた枚は元に戻す"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
import polish  # noqa: E402

OLD = """# 消したファイルが見えない

EBS はすべての書き込みを見ていますが、そのデータの意味までは知りません。

---

<!-- _class: crosshead -->

# SSDはこの問題を<br>もう解いていた

---

# まとめ

- 課金は書いたバイト数
- 削除は TRIM で伝える
"""


def ask_returning(text):
    return lambda messages, rules: (text, {"input": 1, "output": 1, "model": "t"})


def test_takes_rewritten_slides_with_same_shape(monkeypatch):
    monkeypatch.setattr(polish, "PROOF_RULES", "x")
    new = OLD.replace("EBS はすべての書き込みを見ていますが、そのデータの意味までは知りません。",
                      "EBS は書き込みを受け取るだけで、削除済みかは分かりません。")
    md, _, taken = polish.polish(OLD, ask_returning(new))
    assert taken == [1]
    assert "分かりません" in md and "<br>もう解いていた" in md


def test_keeps_slide_when_markup_changes(monkeypatch):
    monkeypatch.setattr(polish, "PROOF_RULES", "x")
    new = OLD.replace("# SSDはこの問題を<br>もう解いていた", "# SSD には TRIM がある")  # <br> が消えた
    md, _, taken = polish.polish(OLD, ask_returning(new))
    assert taken == [] and md.strip() == OLD.strip()


def test_keeps_slide_when_bullets_change_or_text_grows(monkeypatch):
    monkeypatch.setattr(polish, "PROOF_RULES", "x")
    new = OLD.replace("- 削除は TRIM で伝える\n", "- 削除は TRIM で伝える\n- 項目を足した\n")
    assert polish.polish(OLD, ask_returning(new))[2] == []
    longer = OLD.replace("課金は書いたバイト数", "課金は確保したサイズではなく、実際に書き込んだバイト数に応じて決まる")
    assert polish.polish(OLD, ask_returning(longer))[2] == []


def test_slide_count_mismatch_or_failure_keeps_original(monkeypatch):
    monkeypatch.setattr(polish, "PROOF_RULES", "x")
    assert polish.polish(OLD, ask_returning("# 1枚だけ"))[0] == OLD

    def boom(messages, rules):
        raise RuntimeError("down")
    md, u, taken = polish.polish(OLD, boom)
    assert md == OLD and u is None and taken == []
