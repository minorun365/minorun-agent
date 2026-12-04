"""Harness のエージェントが書いた deck.md の言い回しと形の偏りを見る（check_deck.py が style として返す）。

- 形：箇条書きか表が主役の本文スライドが本文の2割を超える、または2枚続く
- 言い回し：core.prompts の STYLE_PATTERNS（パックが持つ。無ければ見ない）
本文スライドは「# 見出し」があり、表紙・中扉・締めでないもの。返すのは [{"n": 何枚目, "msg": 指摘}]
"""
import re

try:
    from core.prompts import STYLE_PATTERNS
except ImportError:  # 公開版の見本には無い
    STYLE_PATTERNS = []

LIMIT = 0.20
SKIP = re.compile(r"_class:\s*[^>]*\b(crosshead|top|end)\b")


def slides(text):
    body = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S)
    return re.split(r"\n\s*---\s*\n", body)


def visible(block):
    b = re.sub(r"<!--.*?-->", "", block, flags=re.S)
    b = re.sub(r"<[^>]+>", "", b)
    return [ln.rstrip() for ln in b.split("\n") if ln.strip()]


def shape(block):
    if re.search(r"^\|", block, re.M):
        return "表"
    if re.search(r"^\s*(?:[-*]|\d+\.)\s+\S", block, re.M):
        return "箇条書き"
    for cls, name in (("flow", "流れのカード"), ("steps", "ステップ"), ("fig", "図"), ("prompt", "原文の一節"), ("point", "結論の1行")):
        if f'class="{cls}"' in block:
            return name
    return None


PLAIN = ("表", "箇条書き")
OTHER_LIMIT = 0.30


def check(text):
    out = []
    blocks = slides(text)
    body = []
    for i, b in enumerate(blocks, 1):
        if not SKIP.search(b) and re.search(r"^# ", b, re.M):
            body.append((i, shape(b)))
    plain = [n for n, s in body if s in PLAIN]
    if body and len(plain) / len(body) > LIMIT:
        out.append({"n": plain[0], "msg": f"箇条書き・表のスライドが本文 {len(body)} 枚中 {len(plain)} 枚（{', '.join(map(str, plain))} 枚目）。"
                                          f"2割（{int(len(body) * LIMIT)} 枚）までにし、残りは中身の種類に合う形へ描き分ける"})
    for kind in sorted({s for _, s in body if s and s not in PLAIN}):
        ns = [n for n, s in body if s == kind]
        if len(body) >= 5 and len(ns) / len(body) > OTHER_LIMIT:
            out.append({"n": ns[0], "msg": f"{kind}のスライドが本文 {len(body)} 枚中 {len(ns)} 枚（{', '.join(map(str, ns))} 枚目）。"
                                          f"1つの形は3割までにし、順序や因果の無い中身は別の形にする"})
    for (a, sa), (b, sb) in zip(body, body[1:]):
        if sa and sb and (sa == sb or (sa in PLAIN and sb in PLAIN)):
            what = "箇条書き・表" if sa in PLAIN else sa
            out.append({"n": b, "msg": f"{what}のスライドが {a}・{b} 枚目と続いている。どちらかを別の形にする"})
    for i, b in enumerate(blocks, 1):
        cross = bool(re.search(r"_class:\s*[^>]*\bcrosshead\b", b))
        for ln in visible(b):
            for name, pat, fix in STYLE_PATTERNS:
                if name == "見出しの読点" and cross:
                    continue
                if name == "種明かしの見出し" and not (cross or ln.startswith("#")):  # 中扉の全行と見出しだけを見る
                    continue
                if re.search(pat, ln):
                    out.append({"n": i, "msg": f"[{name}] {ln.strip()[:40]} → {fix}"})
    return out
