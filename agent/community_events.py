"""JAWS-UG の支部とこれから開かれる勉強会を、興味と地域で絞って返すツール。

元のデータは knowledge/tools/community_events.py が S3 の announcements/jawsug-events.json へ置く。
get_announcements と同じく直接読み、1分だけ手元に持つ。ファイルが無い・壊れているときは例外にせず空を返す。
"""

import datetime
import json
import re
import threading
import time

import boto3
from strands import tool

from settings import JST, KNOWLEDGE_BUCKET, REGION

KEY = "announcements/jawsug-events.json"
MAX_EVENTS = 8
MAX_GROUPS = 5
WEEKDAYS = "月火水木金土日"

# 地方の名前から支部の地域へ広げる（knowledge/tools/community_events.py の REGIONS と同じ）
REGIONS = {
    "北海道": ["札幌", "函館"],
    "東北": ["青森", "いわて", "仙台", "秋田", "山形", "会津"],
    "関東": ["茨城", "栃木", "群馬", "彩の国埼玉", "千葉", "東京", "横浜"],
    "中部": ["新潟", "上越妙高", "富山", "金沢", "福井", "山梨", "長野", "静岡", "浜松", "磐田", "名古屋"],
    "関西": ["京都", "大阪", "神戸"],
    "中国": ["島根", "岡山", "広島"],
    "四国": ["徳島", "香川", "愛媛", "高知"],
    "九州・沖縄": ["福岡", "佐賀", "長崎", "熊本", "大分", "鹿児島", "沖縄"],
}
# 問いの言い方から、支部の地域名・会場の住所に出る語へ寄せる
AREA_ALIASES = {
    "近畿": "関西", "九州": "九州・沖縄", "沖縄": "沖縄", "東海": "名古屋", "愛知": "名古屋", "北陸": "金沢",
    "宮城": "仙台", "岩手": "いわて", "埼玉": "彩の国埼玉", "神奈川": "横浜", "石川": "金沢", "兵庫": "神戸",
    "札幌": "札幌", "都内": "東京", "首都圏": "関東",
}
# 支部の地域名と、会場の住所に出る都道府県名の対応（目的別の支部が地方で開く回を拾うため）
PREFECTURE = {
    "札幌": "北海道", "函館": "北海道", "いわて": "岩手", "仙台": "宮城", "会津": "福島", "彩の国埼玉": "埼玉",
    "横浜": "神奈川", "上越妙高": "新潟", "金沢": "石川", "浜松": "静岡", "磐田": "静岡", "名古屋": "愛知", "神戸": "兵庫",
}
KNOWN_AREAS = {n for names in REGIONS.values() for n in names} | set(REGIONS) | set(AREA_ALIASES)
PREF_SUFFIX = {"東京": "都", "京都": "府", "大阪": "府", "北海道": ""}
ONLINE_WORDS = ("オンライン", "online", "リモート", "配信", "家から", "自宅")
# 興味の語の言い換え。支部の keywords・名前・催しの題で引く
INTEREST_ALIASES = {
    "生成ai": ["AI", "生成AI"], "ai": ["AI"], "ml": ["AI", "機械学習"], "機械学習": ["AI", "機械学習"],
    "エージェント": ["AI", "エージェント"], "bedrock": ["AI", "Bedrock"],
    "初心者": ["初心者"], "入門": ["初心者"], "初めて": ["初心者"], "はじめて": ["初心者"], "beginner": ["初心者"],
    "サーバーレス": ["サーバーレス", "Serverless", "Lambda"], "serverless": ["サーバーレス", "Serverless", "Lambda"],
    "セキュリティ": ["セキュリティ", "Security"], "security": ["セキュリティ", "Security"],
    "コンテナ": ["コンテナ"], "データ": ["ビッグデータ", "データ", "BigData"], "iac": ["CDK", "IaC"],
    "re:cap": ["re:Cap", "reCap", "Recap", "re:Invent"], "recap": ["re:Cap", "reCap", "Recap", "re:Invent"],
    "re:invent": ["re:Invent", "re:Cap", "reCap", "Recap"], "lt": ["LT"], "もくもく": ["もくもく"],
}

_cache = {"at": 0.0, "data": None}
_lock = threading.Lock()


def _load():
    """S3 の JSON を1分だけ手元に持つ。無い・読めない・壊れているときは None。"""
    with _lock:
        if time.time() - _cache["at"] > 60:
            data = None
            try:
                body = boto3.client("s3", region_name=REGION).get_object(Bucket=KNOWLEDGE_BUCKET, Key=KEY)["Body"].read()
                data = json.loads(body)
                if not isinstance(data, dict) or not isinstance(data.get("events"), list) or not isinstance(data.get("groups"), list):
                    data = None
            except Exception:
                data = None   # 一覧の権限が無いので、ファイルが無いと AccessDenied になる。どちらも「情報が無い」として扱う
            _cache.update(at=time.time(), data=data)
        return _cache["data"]


def _parse(value):
    try:
        t = datetime.datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=JST)


def jst_label(t):
    """日本時間の「2027-01-14（木） 12:00」。曜日は weekday() から出す。"""
    t = t.astimezone(JST)
    return f"{t:%Y-%m-%d}（{WEEKDAYS[t.weekday()]}） {t:%H:%M}"


def _terms(text):
    return [w for w in re.split(r"[\s、,，・/／]+", (text or "").strip()) if w]


def _interest_words(query):
    words = []
    for w in _terms(query):
        words += INTEREST_ALIASES.get(w.lower(), [w])
    return list(dict.fromkeys(words))


def _area_words(area):
    """地域の問いを（支部の地域名の集合, 会場の住所に出る語の集合, オンラインを含めるか）に広げる。"""
    names, places, online = set(), set(), False
    for w in _terms(area):
        if any(o in w.lower() for o in ONLINE_WORDS):
            online = True
            continue
        if w not in KNOWN_AREAS:
            w = re.sub(r"(都|府|県|市|支部)$", "", w)   # 「東京都」「大阪府」→ 支部の地域名。「京都」はそのまま
        w = AREA_ALIASES.get(w, w)
        if w in REGIONS:
            names |= set(REGIONS[w])
        else:
            names.add(w)
    for n in names:
        places |= _place_words(n)
    return names, places, online


def _place_words(name):
    """支部の地域名から、会場の住所で探す語。「京都」が「東京都」に当たらないよう、都道府県は「京都府」の形で探す。"""
    pref = PREFECTURE.get(name, name)
    words = {pref + PREF_SUFFIX.get(pref, "県")}
    if name in PREFECTURE and name not in ("いわて", "会津", "彩の国埼玉"):
        words.add(name + "市")    # 札幌・神戸・名古屋などの市の名前の支部
    return words


def _match(text, words):
    low = (text or "").lower()
    return any(w.lower() in low for w in words)


@tool
def search_community_events(query: str = "", area: str = "", days: int = 60) -> dict:
    """JAWS-UG（AWS のユーザーグループ）の支部と、これから開かれる勉強会を探す。「次に行ける勉強会は？」「AIの勉強会」「大阪で」「オンラインで参加できる回」のように、イベントのあとに参加できる勉強会・コミュニティを聞かれたときに使う。日時は日本時間。

    Args:
        query: 興味（AI、初心者、サーバーレス、セキュリティ、re:Cap など）。空なら絞らない。
        area: 地域（東京、大阪、関西、九州、オンラインなど）。空なら絞らない。
        days: 今日から何日先までの催しを返すか（1〜180）。
    """
    data = _load()
    if not data:
        return {"as_of": None, "events": [], "groups": [],
                "note": "いまは勉強会の情報がありません。回答では日程に触れず、JAWS-UG 公式の一覧 https://jaws-ug.jp/act/ を案内してください"}
    now = datetime.datetime.now(JST)
    days = max(1, min(int(days or 60), 180))
    until = now + datetime.timedelta(days=days)
    interests = _interest_words(query)
    area_names, area_places, want_online = _area_words(area)
    groups = {g.get("name"): g for g in data["groups"] if isinstance(g, dict)}

    def group_text(name):
        parts = [name]
        for n in (name or "").split("・"):
            g = groups.get(n, {})
            parts += [g.get("theme", ""), g.get("area", ""), " ".join(g.get("keywords", []))]
        return " ".join(parts)

    def in_area(e):
        if not (area_names or want_online):
            return True
        if want_online and e.get("online"):
            return True
        if not area_names:
            return False
        own = [groups.get(n, {}).get("area", "") for n in (e.get("group") or "").split("・")]
        if any(a in area_names for a in own if a):
            return True
        return _match(e.get("place"), area_places)

    events = []
    for e in data["events"]:
        if not isinstance(e, dict):
            continue
        start, end = _parse(e.get("starts_at")), _parse(e.get("ends_at"))
        if not start or not end or end <= now or start > until:
            continue
        if interests and not _match(f"{e.get('title', '')} {group_text(e.get('group'))}", interests):
            continue
        if not in_area(e):
            continue
        events.append((start, {"title": e.get("title", ""), "group": e.get("group", ""),
                               "starts_at": jst_label(start), "ends_at": jst_label(end),
                               "place": e.get("place", ""), "online": bool(e.get("online")), "url": e.get("url", "")}))
    events.sort(key=lambda x: x[0])
    events = [e for _, e in events[:MAX_EVENTS]]

    def group_ok(g, use_interests=True):
        if use_interests and interests and not _match(f"{g.get('name', '')} {g.get('theme', '')} {' '.join(g.get('keywords', []))}", interests):
            return False
        if area_names and g.get("area") and g["area"] not in area_names:
            return False
        if area_names and not g.get("area") and not (use_interests and interests):
            return False    # 地域だけの問いには、その地域の支部を出す
        return True

    with_events = [n for e in events for n in e["group"].split("・")]
    all_groups = [g for g in data["groups"] if isinstance(g, dict)]
    picked = [g for g in all_groups if group_ok(g)]
    if not picked and interests and area_names:
        picked = [g for g in all_groups if group_ok(g, use_interests=False)]   # 興味に合う支部が無ければ、その地域の支部を出す
    # 返す催しを開く支部を先に、続けて条件に合う支部
    order = {n: i for i, n in reversed(list(enumerate(with_events)))}
    picked = [g for g in all_groups if g.get("name") in order and g not in picked] + picked
    picked.sort(key=lambda g: order.get(g.get("name"), len(order)))
    out_groups = [{"name": g.get("name", ""), "area": g.get("area") or g.get("region", ""),
                   "theme": g.get("theme", ""), "url": g.get("url", "")} for g in picked[:MAX_GROUPS]]

    result = {"as_of": data.get("as_of"), "events": events, "groups": out_groups}
    if not events:
        result["note"] = (f"条件に合う今後{days}日の勉強会は見つかりませんでした。支部の connpass を案内し、日程を作らないでください"
                          if out_groups else
                          "条件に合う支部も勉強会も見つかりませんでした。JAWS-UG 公式の一覧 https://jaws-ug.jp/act/ を案内してください")
    return result
