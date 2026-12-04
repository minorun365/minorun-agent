"""書き終えた deck.md の日本語だけを、英語の原文を見せない別のモデル呼び出しで校正する（2026-12-03）。

記事を読んだ流れのまま書くと、英語の直訳の言い回し（「EBS は〜を知りません」「生きたブロック」）が残る。
原文を見せずに日本語だけを読ませると、翻訳調に引っ張られずに直せる。

校正の結果は1枚ずつ受け取る。タグ・見出し・箇条書きの形（骨組み）が元と違う枚、文字数が1割を超えて増えた枚は、
その枚だけ元の文に戻す（崩れや、はみ出しを持ち込まないため）。校正の呼び出しが失敗したら元の deck.md をそのまま使う。
"""
import re

try:
    from core.prompts import PROOF_RULES
except ImportError:  # 公開版の見本には無い
    PROOF_RULES = ""

SPLIT = re.compile(r"\n\s*---\s*\n")
GROW = 1.10


def slides(text):
    return SPLIT.split(text.strip("\n"))


def skeleton(block):
    """文字を除いた形：コメント・タグ・行頭の記号（見出し・箇条書き・表）の並び"""
    marks = re.findall(r"<!--.*?-->|<[^>]+>|^#+ |^\s*[-*] |^\s*\d+\. |^\|", block, re.M | re.S)
    return [re.sub(r"\s+", " ", m) for m in marks]


def visible_len(block):
    b = re.sub(r"<!--.*?-->|<[^>]+>", "", block, flags=re.S)
    return len(re.sub(r"\s", "", b))


def merge(old, new):
    """校正後の全文 new から、元 old と形が同じで長くなりすぎていない枚だけを採る。返すのは (本文, 採った枚の番号)"""
    a, b = slides(old), slides(re.sub(r"\A```\w*\n|\n```\s*\Z", "", new.strip()))
    if len(a) != len(b):
        return old, []
    out, taken = [], []
    for i, (x, y) in enumerate(zip(a, b), 1):
        if x != y and skeleton(x) == skeleton(y) and visible_len(y) <= visible_len(x) * GROW + 2:
            out.append(y)
            taken.append(i)
        else:
            out.append(x)
    return "\n\n---\n\n".join(out) + "\n", taken


def polish(body, ask):
    """ask(messages, rules) -> (text, usage)。返すのは (本文, usage か None, 採った枚の番号)"""
    if not PROOF_RULES or not body.strip():
        return body, None, []
    try:
        text, usage = ask([{"role": "user", "content": [{"text": body}]}], PROOF_RULES)
    except Exception as e:  # 校正は仕上げなので、失敗しても元の本文で公開する
        print(f"polish skipped: {type(e).__name__}: {str(e)[:200]}")
        return body, None, []
    md, taken = merge(body, text)
    return md, usage, taken
