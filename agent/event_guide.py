"""12/19（土）の JAWS-UG のイベント「AI Builders Day 2026」の時間割を引く道具（2026-12-16 追加）。

正本は packs/minorun/data/ai-builders-day.json（告知ページの写しから作った時間割・会場の案内・回ごとの予習）。
packs/build.mjs がイメージへ agent/ai_builders_day.json として写す。予定が変わったときは、
knowledge/tools/event_sessions.py publish で S3 の announcements/ai-builders-day.json を差し替えれば、
Runtime は1分以内にそちらを使う（S3 に無い・壊れているときはイメージの写しで答える）。
"""

import datetime
import json
import re
import time
from pathlib import Path

import boto3
from strands import tool

from event_schedule import TRACKS, minutes, validate
from settings import JST, KNOWLEDGE_BUCKET, REGION

KEY = "announcements/ai-builders-day.json"
BUNDLED = Path(__file__).with_name("ai_builders_day.json")
WINDOW = 25  # 指定の時刻から何分以内に始まる回までを「その時間帯」に含めるか（15:00 なら C の 15:20 の回も入る）
_cache = {"at": 0.0, "data": None}


def _read_s3():
    if not KNOWLEDGE_BUCKET:
        return None
    try:
        body = boto3.client("s3", region_name=REGION).get_object(Bucket=KNOWLEDGE_BUCKET, Key=KEY)["Body"].read()
        data = json.loads(body)
    except Exception as e:
        # まだ置いていないと、S3 は「ファイルが無い」ではなく AccessDenied を返す（一覧の権限を付けていないため）
        if "NoSuchKey" not in str(e) and "AccessDenied" not in str(e):
            print(json.dumps({"event_guide_s3_error": type(e).__name__, "detail": str(e)[:200]}))
        return None
    errors = validate(data)
    if errors:
        print(json.dumps({"event_guide_s3_invalid": errors[:5]}, ensure_ascii=False))
        return None
    return data


def _read_bundled():
    try:
        data = json.loads(BUNDLED.read_text())
    except Exception:
        return None
    return None if validate(data) else data


def load():
    """時間割（S3 の版、無ければイメージの写し）。どちらも無ければ None。1分だけ手元に持つ。"""
    if time.time() - _cache["at"] > 60:
        _cache["data"] = _read_s3() or _read_bundled()
        _cache["at"] = time.time()
    return _cache["data"]


def parse_time(text):
    """「15:00」「15時」「15時半」「17:30」「1730」を分に直す。読めなければ None。"""
    text = (text or "").strip().translate(str.maketrans("０１２３４５６７８９：", "0123456789:"))
    m = re.search(r"(\d{1,2})\s*(?::|時)\s*(半|\d{1,2})?", text) or re.fullmatch(r"(\d{1,2})(\d{2})", text)
    if not m:
        return None
    h = int(m.group(1))
    tail = m.group(2)
    mm = 30 if tail == "半" else int(tail or 0)
    if h < 9:  # 「3時」「5時半」はイベントの時間帯（12〜19時）の午後として読む
        h += 12
    return h * 60 + mm if 0 <= h < 24 and 0 <= mm < 60 else None


def _hhmm(n):
    return f"{n // 60}:{n % 60:02d}"


def _full(s):
    out = {k: s[k] for k in ("id", "track", "start", "end", "minutes", "title", "speakers", "org", "abstract", "audience", "tags") if s.get(k)}
    if s.get("sponsor"):
        out["sponsor"] = True
    if s.get("prep"):
        out["prep"] = s["prep"]
    if s.get("materials"):
        out["materials"] = s["materials"]
    return out


def _short(s):
    out = {k: s[k] for k in ("id", "track", "start", "end", "title", "speakers", "org", "audience", "tags") if s.get(k)}
    out["abstract"] = s["abstract"][:70] + ("…" if len(s["abstract"]) > 70 else "")
    if s.get("sponsor"):
        out["sponsor"] = True
    if s.get("prep"):
        out["prep_terms"] = [p["term"] for p in s["prep"]]
    if s.get("materials"):  # 当日に登壇者が公開した資料（2026-12-19 追加）。URL だけなので短い形にもそのまま載せる
        out["materials"] = [{k: m[k] for k in ("kind", "url") if m.get(k)} for m in s["materials"]]
    return out


def _today():
    return datetime.datetime.now(JST).date()


def _status(date):
    today = _today()
    day = datetime.date.fromisoformat(date)
    return "today" if today == day else ("upcoming" if today < day else "finished")


def _when(date, weekday):
    """答えに書く開催日。「今日」「明日」はラスベガスの日付と取り違えて1日ずれたため、日付と曜日だけにする（2026-12-16）"""
    return f"{int(date[5:7])}/{int(date[8:10])}（{weekday}）"


def _in_window(start, end, t):
    return start <= t < end or t <= start < t + WINDOW


def _slot(data, t, track=""):
    """時刻 t（分）にやっている回と、直後に始まる回をトラックごとにまとめる。無ければ次の枠へ進む。"""
    sessions = data["sessions"]
    hit = [s for s in sessions if _in_window(minutes(s["start"]), minutes(s["end"]), t)]
    # キーノート・休憩などの共通の枠（その時刻に進行中のもの）は、次の枠へ進んでも先頭に残す
    program = [p for p in data.get("program", []) if minutes(p["start"]) <= t < minutes(p["end"])]
    note = ""
    if not hit:
        later = sorted({minutes(s["start"]) for s in sessions if minutes(s["start"]) > t})
        if not later:
            return {"time": _hhmm(t), "tracks": {}, "note": "この時刻より後のセッションはありません"}
        nt = later[0]
        note = f"{_hhmm(t)} はセッションの時間ではありません。次の枠は {_hhmm(nt)} からです"
        t = nt
        hit = [s for s in sessions if _in_window(minutes(s["start"]), minutes(s["end"]), t)]
    rows = sorted(hit, key=lambda s: s["start"])
    # トラックを指定されても、その時間帯にそのトラックの回が無ければ3トラックとも返す（ほかの回を案内できるように）
    shown = (track,) if track and any(s["track"] == track for s in rows) else TRACKS
    tracks = {tr: [_full(s) for s in rows if s["track"] == tr] for tr in shown}
    out = {"time": _hhmm(t), "tracks": tracks}
    empty = [tr for tr, rows in tracks.items() if not rows]
    if empty:
        out["no_session_tracks"] = empty
        out["no_session_note"] = "このトラックはこの時間帯にセッションがありません。ほかのトラックの回で埋めたり、回を作ったりしないでください"
    program += [p for p in data.get("program", []) if _in_window(minutes(p["start"]), minutes(p["end"]), t) and p not in program]
    if program:
        out["program"] = program
    if note:
        out["note"] = note
    return out


def _score(s, words, phrase=""):
    hay = " ".join([s["title"], s["abstract"], s.get("audience", ""), " ".join(s.get("tags", [])), " ".join(s["speakers"]), s.get("org", ""),
                    " ".join(p["term"] for p in s.get("prep", []))]).lower()
    # 「AgentCore Memory」のような語の並びがそのまま出る回を、語の片方だけが出る回より上にする
    return sum(hay.count(w) for w in words) + (10 * hay.count(phrase) if phrase and len(words) > 1 else 0)


def plan_slots(data):
    """1日の予定で1つずつ選ぶ時間帯の始まり。ほかの回の途中に始まる回（C の 15:20）は、同じ時間帯なので数えない。"""
    sessions = data["sessions"]
    return sorted({s["start"] for s in sessions
                   if not any(minutes(o["start"]) < minutes(s["start"]) < minutes(o["end"]) for o in sessions)}, key=minutes)


def _without_ids(value):
    """回のID（A-1500 など）は内部の突き合わせ用。答えに写ることがあったので、モデルへ渡す結果からは外す（2026-12-16）"""
    if isinstance(value, dict):
        return {k: _without_ids(v) for k, v in value.items() if k != "id"}
    return [_without_ids(v) for v in value] if isinstance(value, list) else value


def guide(time_text="", query="", track=""):
    data = load()
    if not data:
        return {"status": "none", "note": "いまは AI Builders Day の時間割の情報がありません。時刻や登壇者を作らずに、告知ページを見てもらうよう伝えてください"}
    ev = data["event"]
    track = (track or "").strip().upper().replace("トラック", "")[:1]
    track = track if track in TRACKS else ""
    out = {"event": {k: ev[k] for k in ("name", "organizer", "date", "weekday", "reception", "open", "close", "venue", "url") if ev.get(k)},
           "status": _status(ev["date"]), "when": _when(ev["date"], ev.get("weekday", "")), "as_of": data.get("as_of", ""),
           "note": ("時刻・トラック・登壇者はこの結果だけを根拠にします。予定は変わることがあります。"
                    "prep は re:Invent 2026 までの発表の予習で、unverified が付いたものは告知ページの説明として紹介します。"
                    "materials は登壇者が当日に X などで公開した資料（slides はスライド、demo はデモページ）です。資料を聞かれたらその URL を出典として添え、"
                    "materials の無い回は「まだ公開が見つかっていない」と伝えて、URL を作りません")}
    out["note"] = (f"開催日は「{out['when']}」と書き、「今日」「明日」とは書きません。"
                   "もう始まっているか・終わったかを聞かれたときだけ status（today・upcoming・finished。日本時間）を根拠にします。") + out["note"]
    if out["status"] == "finished":
        out["note"] = "このイベントは終わっています。過去の時間割として答えてください。" + out["note"]
    t = parse_time(time_text) if time_text else None
    words = [w.lower() for w in re.split(r"[\s、,・/]+", query or "") if w.strip()]
    if t is not None and not words:
        out.update(_slot(data, t, track))
        return out
    pool = data["sessions"]
    if t is not None:
        pool = [s for tr in _slot(data, t, track)["tracks"].values() for s in tr]
        pool = [s for s in data["sessions"] if any(s["id"] == p["id"] for p in pool)]
    elif track:
        pool = [s for s in pool if s["track"] == track]
    if words:
        phrase = " ".join(words)
        ranked = sorted(((_score(s, words, phrase), s) for s in pool), key=lambda x: (-x[0], x[1]["start"]))
        top = ranked[0][0] if ranked else 0
        # いちばん合う回の半分に届かない回は外す（「AgentCore」だけが合う回まで並べない）
        hits = [s for n, s in ranked if n > 0 and n * 2 >= top][:6]
        if hits:
            out["matches"] = [_full(s) for s in sorted(hits, key=lambda s: s["start"])]
            return out
        out["matches"] = []
        out["note_matches"] = "キーワードに合う回はありませんでした。下の一覧から内容の近い回を選ぶか、無いと伝えてください"
    if not track and t is None:
        out["plan_slots"] = plan_slots(data)
        out["plan_note"] = ("1日の予定は plan_slots の時間帯を1つも飛ばさず、それぞれの時刻に始まる回から1つずつ選びます。"
                            "興味に合う回が無い時間帯も、いちばん近い回を選びます。休憩は program にあるものだけです。録画の有無は告知に無いので勧めません")
    out["sessions"] = [_short(s) for s in sorted(pool, key=lambda s: (s["start"], s["track"]))]
    out["program"] = data.get("program", [])
    out["venue"] = {k: ev[k] for k in ("address", "access", "notes") if ev.get(k)}
    return out


@tool
def get_event_sessions(time: str = "", query: str = "", track: str = "") -> dict:
    """2026年12月19日（土）に麻布台で開く JAWS-UG のイベント「AI Builders Day 2026」（3トラック並行）の時間割・登壇者・概要・会場と受付の案内と、各回に関わる re:Invent 2026 の発表の予習を返す。AI Builders Day のセッション選び・1日の予定づくり・「◯時のおすすめ」「◯◯の話をする回は？」・次に聞く回の予習・会場や受付を聞かれたら使う。re:Invent のセッションには使わない（それは search_sessions）。

    Args:
        time: 24時間の HH:MM（例 "15:00"、「17時半」なら "17:30"）。その時刻にやっている回と直後に始まる回を、3トラック分まとめて返す。「次の回」「いまから」は添えられたいまの時刻を渡す
        query: 興味・技術・登壇者・会社のキーワード（例 "MCP 認証"、"AgentCore Memory"）。空白区切りで複数を渡せる。time と一緒に渡すとその時間帯の中で探す
        track: "A"・"B"・"C" のどれか。空なら全トラック
    引数をすべて空にすると、1日の全セッションを短い形と会場の案内で返す（1日の予定を組むとき・会場や受付を聞かれたときに使う）。
    """
    return _without_ids(guide(time, query, track))
