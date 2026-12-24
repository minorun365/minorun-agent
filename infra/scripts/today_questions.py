"""今日の会場からの質問を数え、登壇のスライドに置ける JSON と SVG 1枚を書き出す（AI Builders Day 2026 向け）。

1問1行の表 minorun-agent-conversations と、利用停止・本人の一覧がある表 minorun-agent-usage を読むだけで、
どこにも書き込まない。本人・動作テストの見分け方は監視ページ（infra/lambda/usage-page/usage_page.py）の
_audience をそのまま読み込んで使い、監視ページの「一般利用」と同じ件数を general_questions に出す。
スライドに出す数（questions）は、そこから利用停止中の人の行と、見張りが攻撃と判定した行（FLAG_DROP）を除いた数。

話題は、回答のときに作られた話題名（topic）を決まった分類（CATEGORIES）へキーワードで丸める。
話題名は利用者の質問から作られた自由な文で人名・会社名が入りうるので、出力に出すのは分類名と件数だけにする。
質問の原文・匿名ID・IP は読まない（topic・created_at・anon・user・pk・flag だけを読み、anon・user は人数を数えるのにだけ使う）。

  AWS_PROFILE=sandbox uv run --no-project --with boto3 python infra/scripts/today_questions.py            … 今日（日本時間）
  … today_questions.py --date 2026-12-15                     … 過去の1日
  … today_questions.py --from 2026-12-19T09:00 --to 2026-12-19T17:00   … 時刻で区切る（日本時間）
  … today_questions.py --out <フォルダ> --layout a|b|c --label "17:00 時点"
  … today_questions.py --source page                          … 監視ページの JSON を合言葉で読む（当日はこちら。AWS のログイン切れに左右されない）
  … today_questions.py --sample                               … AWS を読まずに見本の値で描く（数字の右上に「見本」と入る）
"""

import argparse
import collections
import datetime as dt
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
JST = dt.timezone(dt.timedelta(hours=9))
REGION = "us-west-2"
LOG_TABLE = "minorun-agent-conversations"
USAGE_TABLE = "minorun-agent-usage"
# 見張り（turn-flag）が攻撃と判定した行。目的外（off_topic）や不具合の報告は普通の利用者にも付くので残す
FLAG_DROP = {"injection", "abuse"}
TOP = 5
FEW = 10        # これより少ない日は順位を付けずに並べる
SKEW = 0.6      # 1位がこの割合以上なら「偏った日」として1位を大きく見せる
OTHER = "その他"

# 分類と、話題名に入っていたらその分類にする語（小文字で比べる）。上から順に当て、最初に当たった分類にする。
# 「スライド作成」を AgentCore より上に置くのは「AgentCore 記事のスライド化」をスライドに数えるため。
# 「このエージェント」を「みのるん本人」より上に置くのは「みのるんエージェント」を本人に数えないため。
# 「re:Invent の現地情報」を先頭に置くのは、re:Invent 固有の催し（ビルダーセッションなど）を AI Builders Day の「セッション」に数えないため。
# 2026-12-01〜12-15 の話題名（約1,400件）で当たり方を確かめて語を選んだ。
CATEGORIES = [
    ("re:Invent の現地情報", ["ラスベガス", "バッジ", "会場の位置", "会場間", "会場マップ", "の地図", "swag", "ぬいぐるみ", "re:play", "リプレイ",
                           "持ち物", "天気", "現在時刻", "入国", "成田", "ホテル", "食事", "jam", "リストバンド", "乾燥", "mgm", "シーザーズ",
                           "caesars", "ハラーズ", "ウィンへ", "wynn", "ベネチアン", "ヴェネチアン", "アリア", "スフィア", "expo", "エキスポ",
                           "5k", "5km", "5キロ", "ランニング", "モノレール", "シャトル", "バス", "行き方", "移動", "スタバ", "スターバックス",
                           "朝食", "ご飯", "コンビニ", "uber", "便変更", "乗り継ぎ", "荷物", "帰路", "ラウンジ", "ジャケット", "builder quest",
                           "ビルダーズクエスト", "スタンプ", "mixer", "ugl", "パーティー", "japan night", "レゴ", "英語", "営業時間", "開場",
                           "all cert", "ビルダーセッション", "チョークトーク", "ワークショップ", "bling"]),
    ("AI Builders Day のセッション", ["builders day", "aibd", "タイムテーブル", "トラック", "登壇者", "セッション", "聞くべき", "予習",
                                    "時からの", "時台", "午後の", "午前の", "次の回", "基調講演"]),
    ("JAWS-UG・勉強会", ["jaws", "勉強会", "支部", "コミュニティ", "connpass", "re:cap", "recap", "もくもく", "ハンズオン"]),
    ("このエージェントについて", ["みのるんエージェント", "このサイト", "このアプリ", "このエージェント", "アシスタント", "作り方", "仕組み",
                             "料金", "送信先", "名前の記載", "話せる言語", "あいさつ", "挨拶", "何ができる", "アプリの", "会話の記憶"]),
    ("スライド作成", ["スライド", "パワポ", "プレゼン", "資料作成", "動画", "要約"]),
    ("みのるん本人", ["みのるん", "登壇", "著書", "書籍", "の本", "経歴"]),
    ("AgentCore・Strands", ["agentcore", "strands", "ハーネス", "harness", "managed agents", "gateway", "エージェント開発", "マルチエージェント"]),
    ("re:Invent の新発表", ["発表", "アップデート", "更新", "新機能", "re:invent", "reinvent", "キーノート", "keynote", "ergo", "エルゴ",
                          "greenlight", "bedrock", "trainium", "continuum", "wrap-up"]),
    ("AI・クラウドの技術", ["claude", "copilot", "codex", "kiro", "cursor", "devin", "コードレビュー", "rag", "cdk", "ai開発", "aws", "azure",
                          "google", "ネットワーク", "生成ai", "llm", "mcp", "実装", "バグ", "lambda", "s3", "エージェント", "python",
                          "typescript", "rust", "ai", "duckdb", "aurora", "kubernetes", "eks", "iam", "a2ui", "開発ツール", "データ"]),
]
CATEGORY_NAMES = [name for name, _ in CATEGORIES]

# AI Builders Day の当日（12/19）は、会場の位置・行き方・持ち物・食事・天気・開場のような一般的な語を
# 麻布台の会場の話として「AI Builders Day」に数える。re:Invent の現地情報にするのは、ラスベガス・現地の
# ホテル名・re:Invent 固有の催しがはっきり入った話題と、re:Invent の名前と現地の語が一緒に入った話題だけ。
# ほかの日は上の CATEGORIES のまま数える。
AIBD_DAY = "2026-12-19"
AIBD_NAME = "AI Builders Day"
REINVENT_PLACE = ["ラスベガス", "ベガス", "vegas", "mgm", "シーザーズ", "caesars", "ハラーズ", "ウィンへ", "wynn", "ベネチアン",
                  "ヴェネチアン", "venetian", "アリア", "スフィア", "re:play", "リプレイ", "builder quest", "ビルダーズクエスト",
                  "japan night", "ビルダーセッション", "チョークトーク", "bling", "all cert", "ugl", "mixer", "入国", "成田",
                  "便変更", "乗り継ぎ", "帰路", "モノレール", "expo", "エキスポ", "リストバンド", "5k", "5km", "5キロ"]
REINVENT_NAME = ["re:invent", "reinvent", "リインベント"]
_PLACE_WORDS = CATEGORIES[0][1]
AIBD_CATEGORIES = [("re:Invent の現地情報", REINVENT_PLACE),
                   (AIBD_NAME, CATEGORIES[1][1] + [w for w in _PLACE_WORDS if w not in REINVENT_PLACE]
                    + ["受付", "会場", "麻布台", "ヒルズ", "入場", "クローク", "wi-fi", "wifi", "懇親会"])] + CATEGORIES[2:]


def categories_for(day=None):
    """集計する日（YYYY-MM-DD）の分類表。AI Builders Day の当日だけ会場の語の行き先を変える"""
    return AIBD_CATEGORIES if day == AIBD_DAY else CATEGORIES


def classify(topic, day=None):
    """話題名 → 分類名。どれにも当たらない話題と話題名の無い行は「その他」"""
    t = (topic or "").strip().lower()
    if not t:
        return OTHER
    if day == AIBD_DAY and any(_hit(w, t) for w in REINVENT_NAME) and any(_hit(w, t) for w in _PLACE_WORDS + ["会場"]):
        return "re:Invent の現地情報"
    for name, words in categories_for(day):
        if any(_hit(w, t) for w in words):
            return name
    return OTHER


def _hit(word, text):
    """英字だけの語は前後が英字でないときだけ当てる（rag が storage に、iam が william に当たらないように）"""
    if re.fullmatch(r"[a-z0-9]+", word):
        return re.search(rf"(?<![a-z]){word}(?![a-z])", text) is not None
    return word in text


def _page_rules():
    """監視ページの本人・動作テストの見分け方（usage_page._audience など）を、そのまま読み込んで返す"""
    for k, v in {"PAGE_TOKEN": "today-questions", "SESSION_SECRET": "-", "LOG_TABLE": LOG_TABLE, "RUNTIME_ARN": "-", "TOOLS_GATEWAY_ARN": "-",
                 "AWS_DEFAULT_REGION": REGION, "AWS_REGION": REGION}.items():
        os.environ.setdefault(k, v)
    folder = ROOT / "infra/lambda/usage-page"
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location("usage_page_rules", folder / "usage_page.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def bounds(date=None, start=None, end=None, now=None):
    """集計の範囲（日本時間）。--from・--to が無ければ、その日の0時から翌0時（今日なら今）まで"""
    now = (now or dt.datetime.now(JST)).astimezone(JST)   # 日付は日本時間で決める（UTC の朝は日本時間の夜）

    def parse(text):
        t = dt.datetime.fromisoformat(text)
        return t.replace(tzinfo=JST) if t.tzinfo is None else t.astimezone(JST)
    day = dt.date.fromisoformat(date) if date else now.date()
    s = parse(start) if start else dt.datetime.combine(day, dt.time(), JST)
    e = parse(end) if end else min(s.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1), now)
    if e <= s:
        raise SystemExit(f"範囲が空です: {s.isoformat()} 〜 {e.isoformat()}")
    return s, e


def fetch_rows(start, end, session):
    """範囲内の行の、数えるのに要る項目だけ。created_at は日本時間の ISO 文字列なので文字列の大小で切れる"""
    ddb = session.client("dynamodb")
    kwargs = {"TableName": LOG_TABLE, "ProjectionExpression": "created_at, topic, anon, #u, pk, flag",
              "ExpressionAttributeNames": {"#u": "user", "#c": "created_at"},
              "FilterExpression": "#c >= :s AND #c < :e",
              "ExpressionAttributeValues": {":s": {"S": start.isoformat(timespec="seconds")},
                                            ":e": {"S": end.isoformat(timespec="seconds")}}}
    rows = []
    for page in ddb.get_paginator("scan").paginate(**kwargs):
        rows += [{k: v.get("S") for k, v in item.items() if "S" in v} for item in page["Items"]]
    return rows


def fetch_people(session):
    """本人として登録した利用者と、利用停止中の識別子（監視ページと同じ表の同じ行）"""
    ddb = session.client("dynamodb")
    item = ddb.get_item(TableName=USAGE_TABLE, Key={"pk": {"S": "audience#owner"}}, ConsistentRead=True).get("Item", {})
    owners = set(item.get("actors", {}).get("SS", []))
    banned = set()
    kwargs = {"TableName": USAGE_TABLE, "ProjectionExpression": "pk, expires", "FilterExpression": "begins_with(pk, :p)",
              "ExpressionAttributeValues": {":p": {"S": "ban#"}}}
    for page in ddb.get_paginator("scan").paginate(**kwargs):
        for i in page["Items"]:
            if 0 < int(i.get("expires", {}).get("N", "0")) <= dt.datetime.now().timestamp():
                continue  # 期限切れの停止
            kind, value = i["pk"]["S"].split("#")[1:]
            banned.add(("A-" if kind == "a" else "G-") + value)
    return owners, banned


PAGE_URL = "https://agent.minoruonda.com/admin/"


class PageRules:
    """監視ページの JSON（u=general）の行は、本人・動作テストの仕分けが済んでいる。識別子をそのまま人の区別に使う"""
    @staticmethod
    def _audience(r, owners):
        return r.get("audience", "general")

    @staticmethod
    def _actor(r):
        return r.get("identifier") or "unknown"

    @staticmethod
    def _identifier(actor):
        return actor


def fetch_page(start, end, token, url=PAGE_URL, timeout=60):
    """監視ページの JSON（合言葉はヘッダー x-page-token）から範囲内の行と利用停止の識別子を読む。AWS のログインが要らない。
    JSON は1日単位なので、範囲がまたぐ日を順に読んで時刻で切る。行は数えるのに要る項目だけを残す"""
    import urllib.parse
    import urllib.request
    rows, banned, day = [], set(), start.date()
    while day <= (end - dt.timedelta(seconds=1)).date():
        q = urllib.parse.urlencode({"format": "json", "d": day.isoformat(), "u": "general"})
        req = urllib.request.Request(f"{url}?{q}", headers={"x-page-token": token})
        with urllib.request.urlopen(req, timeout=timeout) as res:
            page = json.load(res)
        for i in page.get("questions", []):
            at = dt.datetime.fromisoformat(i["at"]).astimezone(JST)
            if start <= at < end:
                rows.append({"created_at": at.isoformat(timespec="seconds"), "topic": i.get("topic"), "flag": i.get("flag"),
                             "audience": i.get("audience", "general"), "identifier": i.get("identifier") or "unknown"})
        banned |= {b["identifier"] for b in page.get("bans", [])}
        day += dt.timedelta(days=1)
    return rows, banned


def summarize(rows, start, end, rules, owners=frozenset(), banned=frozenset()):
    """行 → 件数・人数・分類の順位。rules は監視ページのモジュール（_audience・_actor・_identifier を使う）"""
    general, shown, excluded = [], [], collections.Counter()
    for r in rows:
        audience = rules._audience(r, owners)
        if audience != "general":
            excluded[audience] += 1
            continue
        general.append(r)
        if rules._identifier(rules._actor(r)) in banned:
            excluded["banned"] += 1
        elif (r.get("flag") or "normal") in FLAG_DROP:
            excluded["attack"] += 1
        else:
            shown.append(r)
    day = start.astimezone(JST).date().isoformat()
    order = [name for name, _ in categories_for(day)]
    counts = collections.Counter(classify(r.get("topic"), day) for r in shown)
    named = sorted(((n, c) for n, c in counts.items() if n != OTHER), key=lambda x: (-x[1], order.index(x[0])))
    top = named[:TOP]
    other = len(shown) - sum(c for _, c in top)
    ranking = [{"category": n, "count": c} for n, c in top] + ([{"category": OTHER, "count": other}] if other else [])
    total = len(shown)
    for item in ranking:
        item["share"] = round(item["count"] / total, 3) if total else 0.0
    hours = collections.Counter(dt.datetime.fromisoformat(r["created_at"]).astimezone(JST).hour for r in shown)
    first = start.hour
    last = (end - dt.timedelta(seconds=1)).hour if end.date() == start.date() else 23
    users = {rules._actor(r) for r in shown} - {"unknown"}
    lead = top[0][1] / total if top and total else 0.0
    state = "empty" if total == 0 else "few" if total < FEW else "skewed" if lead >= SKEW else "normal"
    return {"from": start.isoformat(timespec="minutes"), "to": end.isoformat(timespec="minutes"),
            "questions": total, "users": len(users), "general_questions": len(general),
            "excluded": dict(sorted(excluded.items())), "state": state, "ranking": ranking,
            "hours": [{"hour": h, "questions": hours.get(h, 0)} for h in range(first, last + 1)]}


SAMPLE = {"from": "2026-12-19T00:00+09:00", "to": "2026-12-19T17:00+09:00", "questions": 64, "users": 41,
          "general_questions": 64, "excluded": {}, "state": "normal", "sample": True,
          "ranking": [{"category": AIBD_NAME, "count": 21}, {"category": "AgentCore・Strands", "count": 12},
                      {"category": "JAWS-UG・勉強会", "count": 9}, {"category": "re:Invent の新発表", "count": 8},
                      {"category": "スライド作成", "count": 6}, {"category": OTHER, "count": 8}],
          "hours": [{"hour": h, "questions": q} for h, q in zip(range(9, 17), [2, 3, 9, 14, 8, 11, 10, 7])]}
for _item in SAMPLE["ranking"]:
    _item["share"] = round(_item["count"] / SAMPLE["questions"], 3)


# ---- SVG（スライドの見出しとリード文の下に置く 1120×390。テーマ minorun-glass の色と、既存の図 topics.svg の棒の形に合わせる）----
# 右下はテーマの輪とページ番号が来るので、時点の文字は左のカードの中か右上に置く
W, H = 1120, 390
FONT = "'Hiragino Sans','Noto Sans JP',sans-serif"
NUM = "'Inter Display','Inter','Hiragino Sans',sans-serif"
TITLE, INK, MUTE = "#0d1b24", "#3b4c57", "#6b7f8b"
DEFS = ('<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#1d6fd8"/><stop offset="1" stop-color="#06b6d4"/></linearGradient>'
        '<linearGradient id="pale" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#bfe3f2"/><stop offset="1" stop-color="#cdf1f6"/></linearGradient></defs>')


def _t(x, y, text, size, fill=TITLE, anchor="start", weight=700, family=FONT):
    return (f'<text x="{x:.0f}" y="{y:.0f}" font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}" '
            f'font-family="{family}">{escape(str(text))}</text>')


def _card(x, y, w, h, fill="#ffffff", opacity=".62"):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="26" fill="{fill}" fill-opacity="{opacity}" stroke="#d6e6ed"/>'


def _label(data, label):
    return label or (dt.datetime.fromisoformat(data["to"]).strftime("%-H:%M 時点"))


def _count(item, data, first):
    """件数の文字。偏った日は1位にだけ割合を添える"""
    text = f'{item["count"]}問'
    if first and data["state"] == "skewed":
        text += f'（{round(item["share"] * 10)}割）'
    return text


def _bars(data, x, y, w, row=63, bar=38, name_w=330, size=25):
    """順位の棒。1位だけ濃いグラデ、ほかは淡い色。右端に件数"""
    ranking = data["ranking"]
    out, top = [], max((i["count"] for i in ranking), default=1)
    span = w - name_w - 150
    for n, item in enumerate(ranking):
        cy = y + n * row
        length = max(8, span * item["count"] / top)
        first = n == 0 and item["category"] != OTHER
        fill = "url(#g)" if first else "url(#pale)"
        name_fill = MUTE if item["category"] == OTHER else TITLE
        out.append(_t(x + name_w - 20, cy + bar / 2 + size * .36, item["category"], size, name_fill, "end"))
        out.append(f'<rect x="{x + name_w}" y="{cy}" width="{length:.1f}" height="{bar}" rx="8" fill="{fill}"/>')
        out.append(_t(x + name_w + length + 14, cy + bar / 2 + size * .36, _count(item, data, first), size, name_fill, family=NUM))
    return "".join(out)


def _numbers(data, label, w=330):
    """左のカード：件数・人数・時点"""
    c = w / 2
    return (_card(0, 0, w, H) + _t(c, 118, data["questions"], 96, anchor="middle", family=NUM) + _t(c, 158, "問", 28, INK, anchor="middle")
            + f'<line x1="{c - 100}" y1="186" x2="{c + 100}" y2="186" stroke="#d6e6ed" stroke-width="2"/>'
            + _t(c, 272, data["users"], 72, anchor="middle", family=NUM) + _t(c, 310, "人から", 28, INK, anchor="middle")
            + _t(c, 364, _label(data, label), 20, MUTE, anchor="middle", weight=500))


def _empty(data, label):
    return (_card(160, 20, 800, 350) + _t(560, 130, "まだ質問が届いていません", 40, anchor="middle")
            + _t(560, 200, "いまスマホで1問聞いてみてください", 30, INK, anchor="middle", weight=500)
            + _t(560, 270, "agent.minoruonda.com", 34, "#0891b2", anchor="middle", family=NUM)
            + _t(560, 336, _label(data, label), 20, MUTE, anchor="middle", weight=500))


def _few(data, label):
    """10問未満：順位や割合を出さず、件数と届いた話題を並べる"""
    chips, x, y = [], 380, 70
    for item in data["ranking"]:
        text = f'{item["category"]}  {item["count"]}'
        w = 60 + 24 * len(item["category"]) + 14 * len(str(item["count"]))
        if x + w > W - 20:
            x, y = 380, y + 76
        chips.append(f'<rect x="{x}" y="{y}" width="{w}" height="56" rx="28" fill="#ffffff" fill-opacity=".75" stroke="#bfe3f2"/>'
                     + _t(x + w / 2, y + 37, text, 23, anchor="middle"))
        x += w + 16
    return _numbers(data, label) + _t(380, 40, "届いた話題", 24, MUTE, weight=500) + "".join(chips)


def _layout_a(data, label):
    """案A：左に件数と人数、右に話題の順位"""
    if data["state"] in ("empty", "few"):
        return (_empty if data["state"] == "empty" else _few)(data, label)
    return _numbers(data, label) + _bars(data, 370, 8, W - 370)


def _layout_b(data, label):
    """案B：上に件数の1行、左に順位、右に時間帯ごとの細い棒"""
    if data["state"] in ("empty", "few"):
        return (_empty if data["state"] == "empty" else _few)(data, label)
    q, u = str(data["questions"]), str(data["users"])
    head = (_t(0, 46, q, 56, family=NUM) + _t(8 + 33 * len(q), 46, "問", 28, INK)
            + _t(70 + 33 * len(q), 46, u, 56, family=NUM) + _t(78 + 33 * (len(q) + len(u)), 46, "人から", 28, INK)
            + _t(W, 46, _label(data, label), 20, MUTE, anchor="end", weight=500))
    bars = _bars(data, 0, 86, 770, row=50, bar=32, name_w=320, size=23)
    hours = data["hours"]
    peak = max((h["questions"] for h in hours), default=1) or 1
    spark, step = [], 290 / max(len(hours), 1)
    for i, h in enumerate(hours):
        hh = 170 * h["questions"] / peak
        spark.append(f'<rect x="{815 + i * step:.1f}" y="{320 - hh:.1f}" width="{step * .7:.1f}" height="{hh:.1f}" rx="3" fill="url(#g)"/>')
    for i in (0, len(hours) - 1):
        if hours:
            spark.append(_t(815 + i * step + step * .35, 352, f'{hours[i]["hour"]}時', 18, MUTE, "middle", 500))
    return head + bars + _card(795, 86, 325, 290) + _t(815, 124, "時間帯ごと", 20, MUTE, weight=500) + "".join(spark)


def _layout_c(data, label):
    """案C：1位を大きなカード、2〜5位を小さなカードで並べる"""
    if data["state"] in ("empty", "few"):
        return (_empty if data["state"] == "empty" else _few)(data, label)
    named = [i for i in data["ranking"] if i["category"] != OTHER]
    out = []
    if named:
        top = named[0]
        name = top["category"]
        out.append(f'<rect x="0" y="0" width="520" height="{H}" rx="26" fill="url(#g)"/>')
        out.append(_t(40, 58, "いちばん多かった話題", 22, "#e6f7fb", weight=500))
        out.append(_t(40, 140, name, 40 if len(name) <= 11 else 32, "#ffffff"))
        out.append(_t(40, 270, top["count"], 104, "#ffffff", family=NUM))
        out.append(_t(52 + 60 * len(str(top["count"])), 270, f'問（{round(top["share"] * 100)}%）', 28, "#ffffff"))
        out.append(_t(40, 350, f'全{data["questions"]}問・{data["users"]}人から ／ {_label(data, label)}', 20, "#e6f7fb", weight=500))
    for n, item in enumerate(named[1:5]):
        cx, cy = 550 + (n % 2) * 290, (n // 2) * 205
        out.append(_card(cx, cy, 270, 185))
        out.append(_t(cx + 24, cy + 44, f'{n + 2}位', 20, MUTE, weight=500))
        out.append(_t(cx + 24, cy + 90, item["category"], 23 if len(item["category"]) <= 9 else 19))
        out.append(_t(cx + 24, cy + 154, f'{item["count"]}問', 40, family=NUM))
    return "".join(out)


LAYOUTS = {"a": _layout_a, "b": _layout_b, "c": _layout_c}


def render_svg(data, layout="a", label=None):
    body = LAYOUTS[layout](data, label)
    if data.get("sample"):
        body += f'<rect x="{W - 96}" y="{H - 40}" width="96" height="40" rx="20" fill="#fde68a"/>' + _t(W - 48, H - 12, "見本", 22, "#7c5a00", "middle")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT}">'
            f'{DEFS}{body}</svg>')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--date", help="日本時間の日付 YYYY-MM-DD（既定は今日）")
    p.add_argument("--from", dest="start", help="始まりの時刻（日本時間。例 2026-12-19T09:00）")
    p.add_argument("--to", dest="end", help="終わりの時刻（日本時間）")
    p.add_argument("--out", default="today-questions", help="書き出すフォルダ（today-questions.json と .svg を置く）")
    p.add_argument("--layout", choices=sorted(LAYOUTS), default="a")
    p.add_argument("--label", help="右下に入れる時点の文字（既定は「17:00 時点」の形）")
    p.add_argument("--sample", action="store_true", help="AWS を読まずに見本の値で描く")
    p.add_argument("--source", choices=("aws", "page"), default="aws",
                   help="aws＝表を直接読む（profile sandbox のログインが要る）／page＝監視ページの JSON を合言葉で読む（ネットだけで済む）")
    p.add_argument("--token-file", default=str(ROOT / "infra/.watch-token"), help="--source page の合言葉のファイル")
    a = p.parse_args(argv)
    if a.sample:
        data = SAMPLE
    elif a.source == "page":
        start, end = bounds(a.date, a.start, a.end)
        rows, banned = fetch_page(start, end, Path(a.token_file).read_text().strip())
        data = summarize(rows, start, end, PageRules, banned=banned)
    else:
        import boto3
        start, end = bounds(a.date, a.start, a.end)
        session = boto3.Session(profile_name=os.environ.get("AWS_PROFILE") or None, region_name=REGION)
        rules = _page_rules()
        owners, banned = fetch_people(session)
        data = summarize(fetch_rows(start, end, session), start, end, rules, owners, banned)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "today-questions.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "today-questions.svg").write_text(render_svg(data, a.layout, a.label), encoding="utf-8")
    print(json.dumps({k: data[k] for k in ("from", "to", "questions", "users", "general_questions", "excluded", "state")}, ensure_ascii=False))
    print(f"書き出し: {out / 'today-questions.json'} / {out / 'today-questions.svg'}")


if __name__ == "__main__":
    main()
