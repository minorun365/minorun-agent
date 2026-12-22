"""エージェントのツール。ナレッジベースと Web 検索はツールの Gateway（MCP・IAM 認証）越しに呼ぶ。
鮮度の問いだけは Brave を直接呼ぶ（キーは AgentCore Identity の保管庫 brave から読む）。

ツールの結果はモデルが読みやすい形に整えて返し、画面へ出す情報（地図・照合の予約）は Turn に積む。
"""

import datetime
import email.utils
import html
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import boto3

from mcp_proxy_for_aws.client import aws_iam_streamablehttp_client
from strands import tool
from strands.tools.mcp.mcp_client import MCPClient

import catalog
from url_reader import read_url
from knowledge_context import compact_sources, mark_fragments
from settings import (ASSET_BASE, CONFERENCE_DAYS, JST, KB_RESULTS, KNOWLEDGE_BUCKET, LAS_VEGAS, REGION,
                      SLIDES_BUCKET, SLIDES_RUNTIME, SLIDES_TABLE, SLIDES_TOTAL_DAILY, SLIDES_UNLIMITED, SLIDES_USER_DAILY, SLIDES_GUEST_DAILY, SLIDES_IP_DAILY,
                      TOOLS_GATEWAY_URL, WEB_RESULTS)
import slides
from community_events import search_community_events
from event_guide import get_event_sessions

_mcp = None
_mcp_lock = threading.Lock()


def mcp():
    global _mcp
    with _mcp_lock:
        if _mcp is None:
            client = MCPClient(lambda: aws_iam_streamablehttp_client(
                endpoint=TOOLS_GATEWAY_URL, aws_region=REGION, aws_service="bedrock-agentcore"))
            client.start()
            _mcp = client
        return _mcp


class Turn:
    """1回の質問の間だけ持つ情報（画面へ出すもの・裏の照合）。"""

    current = None

    def __init__(self):
        self.maps = []
        self.verify = None
        self.tool_calls = 0
        self.tools_used = []
        self.x_calls = 0
        self.x_usage = []
        self.url_calls = 0
        self.slides = []  # 受け付けたスライドの依頼（画面へ {"type": "slides"} で送る）
        self.slides_skipped = 0  # 同じ質問で何本か受け付けたあと、上限で作れなかった本数（画面へ {"type": "slides_skipped"} を送る）
        self.slides_skip_reason = ""
        self.slides_login = False  # ログインなしの上限に当たった（画面へ {"type": "slides_login"} を送り、ログイン後に同じ頼みを送り直させる）
        self.user = ""  # ログインした人のハッシュ（していなければ空）
        self.anon = ""  # 匿名IDのハッシュ（確認役が付ける。ログインしていない人のスライドの回数と一覧に使う）
        self.ip = ""  # 送信元IPのハッシュ（確認役が付ける。ログインしていない人のスライドの回数に使う）
        # 保管庫の鍵を読むための通行証。Runtime が質問ごとにヘッダーで渡す
        self.workload_token = None


def _call(name, args):
    result = mcp().call_tool_sync(f"t-{name}", name, args)
    text = "".join(c.get("text", "") for c in result.get("content", []))
    if result.get("status") != "success":
        raise RuntimeError(text[:300])
    return json.loads(text) if text.startswith("{") else {"text": text}


KB_TEXT_LIMIT = 1500


def _grams(text):
    t = re.sub(r"\s+", "", text.lower())
    return {t[i:i + 2] for i in range(len(t) - 1)}


# 時刻を聞く問い。こう聞かれたら、時刻（10:00 など）が書かれた行を優先して残す。
# 語の重なりだけで選ぶと「まで」「って」のようなありふれた語を含む別の行が勝ち、開場時間の行が落ちる
# （12/1「EXPOって何時からいつまでやってるん？」で、4,329字の塊の1,968字目にある開場時間の行が落ちた）
TIME_QUESTION = re.compile(r"何時|いつ|時間|開場|開館|営業|閉ま|何分|when|what time|hours", re.I)
CLOCK = re.compile(r"\d{1,2}[:：]\d{2}")


def _focus(text, query, limit=KB_TEXT_LIMIT):
    """長いチャンクは、先頭の見出しと、問いと重なる語の多い行を残して limit 字に収める。

    事実は1行ずつ並んでいるので、先頭から切ると後ろの行の事実（例：3,500字のチャンクの1,700字目）が
    問いにぴったりでも落ちる。行の順は元のまま保ち、間を飛ばした所には「…」を置く。"""
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    q = _grams(query)
    timely = bool(TIME_QUESTION.search(query))

    def score(i):
        return len(q & _grams(lines[i])) + (10 if timely and CLOCK.search(lines[i]) else 0)

    scored = sorted(range(len(lines)), key=lambda i: (i > 1, -score(i), i))
    keep, used = set(), 0
    for i in scored:
        if used + len(lines[i]) + 1 > limit:
            continue
        keep.add(i)
        used += len(lines[i]) + 1
    out, prev = [], -1
    for i in sorted(keep):
        if i != prev + 1:
            out.append("…")
        out.append(lines[i])
        prev = i
    return "\n".join(out)


def _kb(target, query):
    data = _call(f"{target}___Retrieve", {"retrievalQuery": {"text": query}})
    rows = []
    # Gateway は8件返す。上位だけを渡し、毎問のトークンを減らす
    for r in data.get("retrievalResults", [])[:KB_RESULTS]:
        rows.append({"year": int(r.get("metadata", {}).get("year", 0)),
                     "text": _focus(r.get("content", {}).get("text", ""), query)})
    return rows


@tool
def now() -> dict:
    """いまの日本時間とラスベガス時間（会期中は17時間差）、re:Invent 2026 の会期の何日目かを返す。"""
    return clock()


def clock(jst=None) -> dict:
    """now の中身。アプリが毎問の質問にも添える（日付を言わない問いで now が呼ばれず、終わった回や別の曜日の時間を答えたため。12/4）"""
    jst = jst or datetime.datetime.now(JST)
    lv = jst.astimezone(LAS_VEGAS)
    day = lv.date()
    if day < CONFERENCE_DAYS[0]:
        phase = f"開幕（ラスベガス時間 11/30（月））まであと {(CONFERENCE_DAYS[0] - day).days} 日"
    elif day > CONFERENCE_DAYS[-1]:
        phase = "会期（11/30〜12/4）は終わっています"
    else:
        phase = f"会期 {CONFERENCE_DAYS.index(day) + 1} 日目"
    week = "月火水木金土日"
    zone_label = "太平洋夏時間" if lv.dst() else "太平洋標準時"
    return {"japan": f"{jst:%Y-%m-%d}（{week[jst.weekday()]}） {jst:%H:%M}",
            "las_vegas": f"{lv:%Y-%m-%d}（{week[lv.weekday()]}） {lv:%H:%M}（{zone_label}）",
            "conference": phase,
            "conference_days": "11/30（月）〜12/4（金）、ラスベガス時間"}


# 先頭の回だけ概要を全文で渡す。受付・持ち物・定員のような実務の案内は説明文の末尾に書かれることが多く、
# 240字で切ると届かない（12/1、5Kの「正式な申し込みとゼッケンは Allegiant Stadium」が切れて、古い窓口を案内した）
FULL_ABSTRACTS = 2


@tool
def search_sessions(query: str = "", day: str = "", venue: str = "", session_type: str = "",
                    start_after: str = "", start_before: str = "") -> dict:
    """re:Invent 2026 の公式セッションカタログ（全件の控え）を検索する。
    参加者と会う方法・みのるんの参加スタイルや連絡先は search_2026 で調べる。

    Args:
        query: 英語のキーワード（例: "AgentCore", "serverless", "keynote"）かセッションコード（例: "KEY001"）。登壇者名や会社名も可。
            「朝イチ」「今から何がある」のように時間で探すときは空にして、day と start_after/start_before だけで引く
            （語を入れるとその語を含む回だけになり、ほかの話題の語が混ざると早い回を取りこぼす）
        day: ラスベガス時間の日付 YYYY-MM-DD（2026-11-30〜2026-12-04）。絞らないなら空
        venue: 会場名の一部（MGM Grand / Venetian / Wynn / Caesars Forum / Caesars Palace）。絞らないなら空
        session_type: 形式の一部（Breakout / Chalk talk / Workshop / Builders / Lightning / Code talk / Keynote / Gamified learning / Featured experience）。絞らないなら空
        start_after: この時刻以降に始まる回だけ（ラスベガス時間 HH:MM。「昼食後」なら "13:00"、「夕方」なら "16:00"）。絞らないなら空
        start_before: この時刻より前に始まる回だけ（ラスベガス時間 HH:MM。「午前」なら "12:00"）。絞らないなら空
    """
    retrieved, total, hits, by_type = catalog.search(query, day, venue, session_type,
                                                     start_after=start_after, start_before=start_before)
    turn = Turn.current
    if turn is not None and hits and turn.verify is None:
        turn.verify = catalog.start_verify([h["code"] for h in hits], query)
    extra = {}
    if query.strip() and (start_after or start_before):
        # 語と時刻を両方入れると、その語を含む回だけで「朝イチ」を決めてしまう（11/30「Keynoteは？朝イチは？」で
        # "keynote" を入れたまま朝の回を探し、8:00 開始の36本を飛ばして 8:30 の1本を答えた）。同じ時間帯の全体を添える
        _, all_total, _, all_types = catalog.search("", day, venue, session_type,
                                                    start_after=start_after, start_before=start_before)
        extra = {"same_time_without_query": {"matched": all_total, "by_type": all_types}}
    return {"snapshot_time_jst": retrieved[:16].replace("T", " "), "matched": total, **extra,
            "note": "時刻はラスベガス時間。jst_start は日本時間。sessions は当たった中の先頭だけで、"
                    + ("語の一致が強い順（時刻順ではない）。" if query.strip() else "開始の早い順。")
                    + "by_type は当たった全件の形式ごとの件数と最初の開始で、sessions に無い形式も"
                    "ここにあれば「無い」と言わず session_type で絞って引き直す。"
                    "same_time_without_query は語を外した同じ時間帯の全体で、「最初の回」「朝イチ」はこちらの first_start で答える",
            "by_type": by_type, "sessions": [catalog.view(h, full=n < FULL_ABSTRACTS) for n, h in enumerate(hits)]}


@tool
def search_2026(query: str) -> dict:
    """2026年の re:Invent の情報（公式サイトの案内と、2026年に向けた参加者の記事）をナレッジベースから探す。会場・移動・食事・持ち物・参加の実務はまずこれ。
    みのるん本人が公開したプロフィール・現地の過ごし方・よくいる場所・連絡先も含む。「みのるんと会うには？」はまずこれで探す。

    Args:
        query: 探したい内容を日本語の自然な文で（例: バッジの受け取り場所）
    """
    return {"year": "2026年の情報", **compact_sources(mark_fragments(_kb("kb-2026", query)))}


@tool
def search_past(query: str) -> dict:
    """2025年以前の re:Invent の参加記・資料をナレッジベースから探す。答えでは必ず「◯年は〜だった」と年を付けて過去の参考として使う。

    Args:
        query: 探したい内容を日本語の自然な文で
    """
    return {"year": "2025年以前の情報（過去の参考）", **compact_sources(mark_fragments(_kb("kb-past", query)))}


# 認定試験の問題を流出させて売るサイト（ブレインダンプ）。AWS 認定の規約は使うことを禁じており、
# 出典に付けると受験者に不正を勧めることになるので、Web 検索の結果から落とす（11/29 AIB の勉強法の回答で出典に出た）
EXAM_DUMP_HOSTS = ("examtopics.com", "itexams.com", "pass4success.com", "exam-labs.com", "examcollection.com",
                   "killexams.com", "certkiller.com", "passleader.com", "prepaway.com", "vceplus.io", "certleader.com",
                   "passitdump.com", "marks4sure.com", "certification-questions.com", "skillcertpro.com")


def _exam_dump(url):
    host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    return "dump" in host or any(host == h or host.endswith("." + h) for h in EXAM_DUMP_HOSTS)


def _drop_dumps(results):
    return [r for r in results if not _exam_dump(r.get("url"))]


@tool
def search_web(query: str) -> dict:
    """Web を検索する。ナレッジベースに無いこと、最新の発表やニュースを調べるときに使う。

    Args:
        query: 検索語（日本語でも英語でも可）
    """
    data = _call("web___WebSearch", {"query": query, "maxResults": WEB_RESULTS})
    return {"results": [{"title": r.get("title"), "url": r.get("url"), "published": r.get("publishedDate"),
                         "text": (r.get("text") or "")[:700]} for r in _drop_dumps(data.get("results", []))]}


_brave_key = None


def _brave_api_key():
    """保管庫 brave から Brave のキーを読む。

    Runtime が workload token を渡すのはユーザーID付きで呼ばれたときだけで、入口の Gateway 経由では来ない。
    そのときは CDK で作った名前付きのワークロード ID（環境変数 BRAVE_WORKLOAD）で自分で取る。
    SDK の IdentityClient.get_api_key は async なので使わず、boto3 を同期で呼ぶ。
    """
    client = boto3.client("bedrock-agentcore", region_name=REGION)
    token = Turn.current.workload_token if Turn.current else None
    if not token and os.environ.get("BRAVE_WORKLOAD"):
        token = client.get_workload_access_token(workloadName=os.environ["BRAVE_WORKLOAD"])["workloadAccessToken"]
    if not token:
        raise RuntimeError("Brave のキーを取れない（workload token が無く、BRAVE_WORKLOAD も無い）")
    key = client.get_resource_api_key(resourceCredentialProviderName="brave",
                                      workloadIdentityToken=token)["apiKey"]
    if not isinstance(key, str) or not key:
        raise RuntimeError("Brave のキーが文字列で返らなかった")
    return key


def _brave(query, freshness="pw"):
    global _brave_key
    if _brave_key is None:
        _brave_key = _brave_api_key()
    params = {"q": query, "country": "JP", "search_lang": "jp", "ui_lang": "ja-JP", "count": WEB_RESULTS}
    if freshness:
        params["freshness"] = freshness
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request("https://api.search.brave.com/res/v1/web/search?" + q,
                                 headers={"Accept": "application/json", "X-Subscription-Token": _brave_key})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.load(res)


@tool
def search_recent(query: str) -> dict:
    """直近1週間に公開された Web の情報を探す（Brave Search）。「今週」「最新」「さっき発表された」「当日の変更」など鮮度が要る問いに使う。見つからなければ search_web で期間を外して探し直す。

    Args:
        query: 検索語（日本語でも英語でも可）
    """
    data = _brave(query)
    return {"period": "直近1週間", "results": [
        {"title": r.get("title"), "url": r.get("url"), "age": r.get("age") or r.get("page_age"),
         "text": (r.get("description") or "")[:500]} for r in _drop_dumps(data.get("web", {}).get("results", []))]}


@tool
def search_japanese(query: str) -> dict:
    """期間を絞らず日本語の公開Web情報を探す。人物の名前・通称・ブログ・XのIDを探すとき、ナレッジベースで答えが足りなければ使う。

    Args:
        query: 人物名やキーワード。所属や活動分野が分かれば含める
    """
    data = _brave(query, freshness="")
    return {"results": [{"title": r.get("title"), "url": r.get("url"),
                         "text": (r.get("description") or "")[:700]}
                        for r in _drop_dumps(data.get("web", {}).get("results", []))]}


def _x_search(operation, args):
    turn = Turn.current
    if turn is None or turn.x_calls >= 2:
        return {"status": "turn_limit", "results": []}
    turn.x_calls += 1
    data = _call("x___" + operation, args)
    turn.x_usage.append({"operation": operation, "status": data.get("status"),
                        "estimated_usd": data.get("estimated_usd"),
                        "reserved_usd": data.get("reserved_usd")})
    return data


@tool
def search_x_users(query: str) -> dict:
    """Xの公開プロフィールを検索する。人物名・通称で日本語Web検索し、公開リンクから見つけた@IDで照会する。同名の候補は同一人物と決めつけない。

    Args:
        query: @から始まる正確なユーザーID（名前や通称はsearch_japaneseで先に調べる）
    """
    return _x_search("users", {"query": query})


@tool
def search_x_posts(query: str, hours: int = 24) -> dict:
    """Xの最新の公開投稿をキーワードで検索する。会期中の現地の様子・速報・最新の話題や、利用者がXの投稿を求めたときに使う。既定は過去24時間、新しい順で最大10件。公式情報と体験談を区別し、投稿時刻とURLを添えて答える。

    Args:
        query: キーワード。例: 'reInvent lang:ja -is:retweet'。確認済みの投稿者はfrom:ID、話題の別名はORで指定できる
        hours: 遡る時間（1〜167）。今日の状況には24、直近数日なら72など。7日より古い投稿は対象外
    """
    return _x_search("posts", {"query": query, "hours": hours})


# AWS What's New の RSS（直近100件・約10日分）。10分だけ手元に持つ
WHATS_NEW = "https://aws.amazon.com/about-aws/whats-new/recent/feed/"
_feed = {"at": 0.0, "items": []}


def _whats_new_items():
    if time.time() - _feed["at"] > 600:
        req = urllib.request.Request(WHATS_NEW, headers={"User-Agent": "minorun-agent/1.0"})
        with urllib.request.urlopen(req, timeout=10) as res:
            root = ET.fromstring(res.read())
        items = []
        for it in root.iter("item"):
            body = html.unescape(re.sub(r"<[^>]+>", " ", it.findtext("description") or ""))
            when = email.utils.parsedate_to_datetime(it.findtext("pubDate"))
            items.append({"title": it.findtext("title") or "", "url": it.findtext("link") or "",
                          "published_jst": when.astimezone(JST).strftime("%Y-%m-%d %H:%M"),
                          "categories": [c.text.split("/")[-1] for c in it.findall("category") if c.text],
                          "detail": re.sub(r"\s+", " ", body).strip()})
        _feed.update(at=time.time(), items=items)
    return _feed["items"]


@tool
def search_whats_new(query: str = "") -> dict:
    """AWS 公式の What's New（新機能・アップデートの発表）を、直近約10日分から探して技術的な詳細つきで返す。「最近のアップデート」「◯◯の新機能」「今週発表されたもの」を聞かれたときに使う。

    Args:
        query: 英語のキーワード（例: "Bedrock", "AgentCore", "Lambda"）。空なら新しい順に返す
    """
    items = _whats_new_items()
    words = [w.lower() for w in re.split(r"[\s,、]+", query) if w]
    if words:
        def score(i):
            text = (i["title"] + " " + " ".join(i["categories"]) + " " + i["detail"]).lower()
            return sum(3 if w in i["title"].lower() else 1 for w in words if w in text)
        items = sorted((i for i in items if score(i)), key=score, reverse=True)
    picked = items[:6]
    return {"source": "AWS What's New（公式）", "covers": f"直近{len(_feed['items'])}件",
            "matched": len(items), "items": [{**i, "detail": i["detail"][:1200]} for i in picked]}


# AWS ブログ全体（英語の各ブログと日本語ブログ）。aws.amazon.com のブログ一覧と同じ検索 API を新しい順で引き、上位2件は本文も読む
BLOG_SEARCH = "https://aws.amazon.com/api/dirs/items/search"


def _get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "minorun-agent/1.0"})
    with urllib.request.urlopen(req, timeout=10) as res:
        return res.read().decode("utf-8", "replace")


def _blog_body(url):
    page = _get(url)
    m = re.search(r'<section class="blog-post-content[^>]*>(.*?)</section>', page, re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", m.group(1) if m else ""))
    return re.sub(r"\s+", " ", text).strip()[:2000]


@tool
def search_aws_blog(query: str, japanese: bool = False) -> dict:
    """AWS 公式ブログ（News Blog・Machine Learning Blog などの全ブログ、または日本語ブログ）を新しい順に検索する。新機能の詳しい解説、会期中の発表のまとめ（re:Invent の Top announcements など）、日本語の「週刊AWS」を探すときに使う。上位2件は本文の冒頭も返す。

    Args:
        query: キーワード（英語のブログなら英語。例: "re:Invent 2026 announcements", "AgentCore"）
        japanese: 日本語ブログ（aws.amazon.com/jp/blogs）を探すなら true
    """
    q = urllib.parse.urlencode({"item.directoryId": "blog-posts", "sort_by": "item.additionalFields.createdDate",
                                "sort_order": "desc", "size": 6, "item.locale": "ja_JP" if japanese else "en_US",
                                "q": query, "q_operator": "AND"})
    data = json.loads(_get(f"{BLOG_SEARCH}?{q}"))
    posts = []
    for n, it in enumerate(data.get("items", [])):
        f = it["item"]["additionalFields"]
        post = {"title": html.unescape(f.get("title", "")), "url": f.get("link"),
                "published_jst": datetime.datetime.fromisoformat(f["createdDate"].replace("Z", "+00:00")).astimezone(JST).strftime("%Y-%m-%d %H:%M"),
                "excerpt": html.unescape(re.sub(r"<[^>]+>", " ", f.get("postExcerpt", "")))[:400]}
        if n < 2:
            try:
                post["body"] = _blog_body(post["url"])
            except Exception:
                pass
        posts.append(post)
    return {"source": "AWS 公式ブログ" + ("（日本語）" if japanese else ""), "matched": data.get("metadata", {}).get("totalHits"),
            "posts": posts}


# 速報は S3 の1ファイル（knowledge/tools/announce.py が書く）。ナレッジベースの取り込みを待たずに出せるよう直接読み、1分だけ手元に持つ
_news = {"at": 0.0, "items": []}


@tool
def get_announcements() -> dict:
    """みのるんが現地から足した速報（新しい発表・混雑・会場や時間の変更など）を新しい順に返す。会期中の「いまどうなってる？」「混んでる？」「何か変更あった？」や、当日の状況を聞かれたときに使う。"""
    if time.time() - _news["at"] > 60:
        try:
            body = boto3.client("s3", region_name=REGION).get_object(
                Bucket=KNOWLEDGE_BUCKET, Key="announcements/latest.json")["Body"].read()
            _news["items"] = json.loads(body).get("items", [])
        except Exception as e:
            # まだ速報が1件も無いと、S3 は「ファイルが無い」ではなく AccessDenied を返す（一覧の権限を付けていないため）
            if "NoSuchKey" not in str(e) and "AccessDenied" not in str(e):
                raise
            _news["items"] = []
        _news["at"] = time.time()
    items = sorted(_news["items"], key=lambda i: i.get("at", ""), reverse=True)[:10]
    return {"note": "時刻は日本時間。みのるんが現地で確かめて書いた速報", "items": items} if items else \
        {"items": [], "note": "いまは速報がありません。回答では速報に触れないでください"}


with open(__import__("pathlib").Path(__file__).with_name("maps.json")) as f:
    MAPS = json.load(f)["images"]


def map_payload(map_id):
    """画面へ送る画像の情報（未登録の ID なら None）。"""
    m = next((m for m in MAPS if m["id"] == map_id), None)
    return m and {"id": m["id"], "src": f"{ASSET_BASE}/maps/{m['file']}", "alt": m["alt"], "caption": m["caption"],
                  **{k: m[k] for k in ("alt_en", "caption_en") if m.get(k)},  # 英語の画面で使う説明
                  "width": m["width"], "height": m["height"], "source_url": m["page_url"]}


def show_map(map_id: str = "campus-map-2026") -> dict:
    """質問に合う登録済みの画像を回答へ添える。写真は過去の体験の参考として年を明示する。

    Args:
        map_id: 下の画像一覧にあるID。質問に直接関係する画像を1枚選ぶ。
    """
    m = next((m for m in MAPS if m["id"] == map_id), None)
    if m is None:
        return {"shown": False, "error": "unknown_image", "available_ids": [m["id"] for m in MAPS]}
    shown = map_payload(map_id)
    if Turn.current is not None and all(x["id"] != m["id"] for x in Turn.current.maps):
        Turn.current.maps.append(shown)
    return {"shown": True, "year": m["year"], "caption": m["caption"], "covers": m["covers"], "not_covers": m["not_covers"],
            "source_url": m["page_url"]}


# 索引とツールの説明を一致させ、新しい画像をモデルから選べるようにする。
image_catalog_description = "\n画像一覧：\n" + "\n".join(
    f"- {m['id']}：{m['caption']}。使用場面：{'／'.join(m['show_when'])}。注意：{m['not_covers']}"
    for m in MAPS)
show_map = tool(description=show_map.__doc__.split("Args:")[0].strip() + image_catalog_description)(show_map)

@tool
async def fetch_url(url: str) -> dict:
    """指定された公開URLの本文を読み、内容の確認や短い要約に使う。検索の抜粋ではなくページを直接取得する。HTML・テキスト対応。ログインや画像だけの資料には対応しない。

    Args:
        url: 利用者が渡した、または検索結果にあるHTTP(S)のURL
    """
    turn = Turn.current
    if turn is None or turn.url_calls >= 2:
        return {"status": "turn_limit", "note": "この質問でのURL取得上限です"}
    turn.url_calls += 1
    return await read_url(url)


def _start_slides(material, request, turn):
    return slides.start(material, request, turn.user, runtime=SLIDES_RUNTIME, table=SLIDES_TABLE, bucket=SLIDES_BUCKET,
                        user_daily=SLIDES_USER_DAILY, total_daily=SLIDES_TOTAL_DAILY,
                        unlimited=turn.user in SLIDES_UNLIMITED, anon=turn.anon, ip=turn.ip,
                        guest_daily=SLIDES_GUEST_DAILY, ip_daily=SLIDES_IP_DAILY)


@tool
def make_slides(url: str = "", request: str = "", topic: str = "", notes: str = "", sources: list[str] | None = None,
                basis: str = "research") -> dict:
    """みのるんのスライドテーマで解説スライドを作り始める。ログインしていなくても使える（ログインなしは1日2本、ログインした人は記事から作るものと合わせて1日5本まで）。
    でき上がりまで5〜10分ほどかかり、画面にサムネイルとビューアへのリンクが自動で出る（画面を離れても、右上のアイコンの「作ったスライド」から開ける）。複数本を頼まれたら1本ずつ呼ぶ（1回の質問で5本まで。1日の上限の中で数え、返事の remaining が今日あと何本作れるか）。
    作り方は2つ。記事から作るときは url だけを渡す。調べてまとめるときは url を空にし、topic・notes・sources を渡す。
    テーマや記事の話題は re:Invent・AWS に限らない（他社の製品・一般の技術・ビジネスなども作る）。断るのはテーマそのものが有害なときだけ。

    Args:
        url: 利用者が渡した記事の公開URL（http または https）。調べてまとめるときは空
        request: 利用者の頼み方の一言（例: 初心者向けに、10枚くらいで）。無ければ空
        topic: 調べてまとめるときのテーマ（例: Strands Agents の新機能）。100字まで
        notes: 調べてまとめるときの材料。検索で確かめた事実だけを、出典の番号［1］［2］を付けた箇条書きで1500〜6000字。年が分かる事実は年を書く。basis が given なら、利用者が渡した内容を言い換えず削らずに写す（100字から）。mixed なら、利用者が渡した内容のあとに、検索で確かめた事実を出典の番号つきで続ける
        sources: notes の出典のページのURL（番号の順、5件まで）。ナレッジベースだけで URL が無ければ空
        basis: notes の出どころ。research＝自分で検索して確かめた事実（既定）。given＝利用者が質問の文面で渡した内容（業務の手順・メモ・構成案など）を、検索せずにそのまま材料にした。mixed＝利用者が渡した内容に、検索で確かめた事実を足した。表紙とビューアの「調べてまとめた」の言い方がこれで変わる
    """
    turn = Turn.current
    if turn is None:
        return {"status": "error"}
    # 1回の質問で複数本を頼まれたら、1本ずつ呼ばれる。同じ材料の二度目と、安全弁の本数を超えた分だけ断る
    if url.strip() and any(d.get("_url") == url.strip() for d in turn.slides):
        return {"status": "duplicate", "note": "このURLはこの質問ですでに受け付けています。もう一度は作りません"}
    if len(turn.slides) >= slides.MAX_PER_TURN:
        return {"status": "too_many", "note": f"1回の質問で受け付けるのは{slides.MAX_PER_TURN}本までです。残りは次の質問で頼んでください"}
    material = url if url.strip() else slides.topic_material(topic, notes, sources, basis)
    try:
        result = _start_slides(material, request, turn)
    except Exception as e:  # 道具の例外はモデルに「失敗」とだけ伝わるので、status にして画面にも出す
        print(json.dumps({"make_slides_error": type(e).__name__, "detail": str(e)[:300]}))
        result = {"status": "error", "note": "受け付けられませんでした。少し時間をおいて、もう一度頼んでください"}
    if result.get("status") == "guest_limit":
        turn.slides_login = True
    # 何本か受け付けたあとで上限に当たった分は、画面がカードの下に本数と理由を出す（受け付けた回は本文を描かないため。2026-12-02）
    if result.get("status") in ("limit", "guest_limit", "busy", "error") and turn.slides:
        turn.slides_skipped += 1
        turn.slides_skip_reason = result["status"]
    if result.get("status") == "accepted":
        turn.slides.append({"job": result["job"], "base": f"/s/{result['job']}/", "label": result.get("label", ""),
                            **({"_url": url.strip()} if url.strip() else {}),
                            **({"remaining": result["remaining"]} if "remaining" in result else {})})
    return {k: v for k, v in result.items() if k != "job"}


ALL = [now, search_sessions, search_2026, search_past, search_web, search_recent, search_japanese, search_x_users, search_x_posts, search_whats_new, search_aws_blog, get_announcements, get_event_sessions, search_community_events, show_map, fetch_url, make_slides]
