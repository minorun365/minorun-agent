"""回答の出典リンクを、その会話でモデルが見た URL と照らし合わせて直す。

モデルは道具の結果や指示文にある URL を書き写すときに、途中を落とすことがある
（12/1「英語喋れんけどいける？」で https://github.com/minorun365/live-dictation を
https://github.com/live-dictation と書き、押すと別物の 404 へ飛んだ）。
見た URL に同じ形が無いリンクは、同じホストで末尾の名前が同じ URL が1つだけ見つかれば、それに差し替える。
候補が無い・複数あるときは本文をそのまま残し、ログに link_unverified を出す（消すと正しい出典まで失うため）。
"""
import json
import re
import urllib.parse

LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
URL = re.compile(r"https?://[^\s\"'<>\\\])}|`]+")
TRAIL = ".,;:!?。、）」』"
JOINED = re.compile(r"(https?://[^\s\"'<>\\\])}|`]+?)-(\s*\[\d{4}年\])")


def _norm(url):
    url = urllib.parse.unquote(url.strip().rstrip(TRAIL))
    p = urllib.parse.urlsplit(url)
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/-") or ""
    return f"{host}{path}" + (f"?{p.query}" if p.query else "")


def _tail(url):
    """ホストと、パスの最後の名前（短すぎる名前は取り違えるので使わない）。"""
    p = urllib.parse.urlsplit(urllib.parse.unquote(url.strip().rstrip(TRAIL)))
    parts = [s for s in p.path.split("/") if s]
    last = parts[-1].strip("-") if parts else ""
    return (p.netloc.lower().removeprefix("www."), last) if len(last) >= 6 else None


def _segments(url):
    p = urllib.parse.urlsplit(urllib.parse.unquote(url.strip().rstrip(TRAIL)))
    return [s.strip("-") for s in p.path.split("/") if s.strip("-")]


def _inside(a, b):
    """a の名前の並びが、順を保ったまま b に含まれる（途中の名前が落ちた・足された書き写しだけを同じと見る）。"""
    it = iter(b)
    return all(s in it for s in a)


def _same_page(written, candidate):
    w, c = _segments(written), _segments(candidate)
    return _inside(w, c) or _inside(c, w)


def _hyphen_only(written, seen_url):
    """2つの URL が、パスの末尾の「-」の数だけで違う。"""
    a, b = (urllib.parse.urlsplit(u.strip().rstrip(TRAIL)) for u in (written, seen_url))
    pa, pb = a.path.rstrip("/"), b.path.rstrip("/")
    return pa != pb and pa.rstrip("-") == pb.rstrip("-") and a.query == b.query


def known_urls(*texts):
    """指示文・会話（道具の結果を含む）から URL を集める。値は元の書き方。"""
    seen = {}
    for t in texts:
        if not isinstance(t, str):
            t = json.dumps(t, ensure_ascii=False, default=str)
        # ナレッジの行は URL で終わり、次の行は「- [2026年]」で始まる。検索結果では改行が消えて
        # 「…/items/abc- [2026年]」とつながることがあるので、次の行の「-」を URL に含めない（12/8 に64本中4本）
        t = JOINED.sub(r"\1 \2", t)
        for u in URL.findall(t):
            u = u.rstrip(TRAIL)
            seen.setdefault(_norm(u), u)
    return seen


def fix(text, seen):
    """(直した本文, [{"from", "to"}], [見つからなかった URL]) を返す。直すものが無ければ本文は同じ文字列。"""
    fixed, unverified = [], []
    by_tail = {}
    for n, u in seen.items():
        k = _tail(u)
        if k:
            by_tail.setdefault(k, set()).add(n)

    def sub(m):
        label, url = m.group(1), m.group(2)
        n = _norm(url)
        if n in seen:
            # 末尾の「-」の数だけが違うときは、見た URL の書き方へ戻す（照合では同じと見るが、
            # Speaker Deck・Qiita は「-」を1つ足すと 404 になる。12/1〜12/7 に利用者の回答で9件。
            # モデルが検索結果のつながった「URL-」を写したもので、known_urls はその「-」を外して覚える）
            to = seen[n]
            if _hyphen_only(url, to):
                fixed.append({"from": url, "to": to})
                return f"[{label}]({to})"
            return m.group(0)
        cands = {n for n in by_tail.get(_tail(url) or ("", ""), set()) if _same_page(url, seen[n])}
        if len(cands) == 1:
            to = seen[next(iter(cands))]
            fixed.append({"from": url, "to": to})
            return f"[{label}]({to})"
        unverified.append(url)
        return m.group(0)

    out = LINK.sub(sub, text)
    return (out if fixed else text), fixed, unverified
