"""AI Builders Day の時間割の検査（標準ライブラリだけで動く）。

Runtime（agent/event_guide.py）が S3 の版を使ってよいかの判断と、
knowledge/tools/event_sessions.py check の両方がこれを使う。
"""

import datetime
import re

TRACKS = ("A", "B", "C")
PREP_NOTE_MAX = 130  # 予習1件の字数の上限（3行以内に収める）


def minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def validate(data):
    """時間割の不備を並べる（無ければ空）。Runtime が S3 の版を使うかの判断と、event_sessions.py check の両方で使う。"""
    errors = []
    if not isinstance(data, dict):
        return ["JSON の一番外がオブジェクトではない"]
    event = data.get("event") or {}
    for k in ("name", "date", "venue", "url"):
        if not event.get(k):
            errors.append(f"event.{k} が無い")
    try:
        datetime.date.fromisoformat(event.get("date", ""))
    except ValueError:
        errors.append("event.date が YYYY-MM-DD ではない")
    sessions = data.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        return errors + ["sessions が空"]
    seen = set()
    for s in sessions:
        sid = s.get("id", "?")
        if sid in seen:
            errors.append(f"{sid}: id が重複")
        seen.add(sid)
        for k in ("track", "start", "end", "title", "speakers", "abstract"):
            if not s.get(k):
                errors.append(f"{sid}: {k} が無い")
        if s.get("track") not in TRACKS:
            errors.append(f"{sid}: track が A・B・C ではない")
        try:
            a, b = minutes(s["start"]), minutes(s["end"])
        except Exception:
            errors.append(f"{sid}: start・end が HH:MM ではない")
            continue
        if a >= b:
            errors.append(f"{sid}: 終わりが始まりより前")
        if s.get("minutes") and s["minutes"] != b - a:
            errors.append(f"{sid}: minutes {s['minutes']} が時刻の差 {b - a} と合わない")
        for p in s.get("prep", []):
            if not p.get("term") or not p.get("note") or not str(p.get("url", "")).startswith("https://"):
                errors.append(f"{sid}: 予習に term・note・https の url が無い")
            elif len(p["note"]) > PREP_NOTE_MAX:
                errors.append(f"{sid}: 予習「{p['term']}」が{len(p['note'])}字（{PREP_NOTE_MAX}字まで）")
        for m in s.get("materials", []):
            if m.get("kind") not in ("slides", "demo") or not str(m.get("url", "")).startswith("https://"):
                errors.append(f"{sid}: 資料に kind（slides・demo）と https の url が無い")
    # 同じトラックで時刻が重なっていないか
    for t in TRACKS:
        rows = sorted((minutes(s["start"]), minutes(s["end"]), s.get("id")) for s in sessions
                      if s.get("track") == t and re.fullmatch(r"\d{1,2}:\d{2}", str(s.get("start", "")))
                      and re.fullmatch(r"\d{1,2}:\d{2}", str(s.get("end", ""))))
        for (a1, b1, i1), (a2, _b2, i2) in zip(rows, rows[1:]):
            if a2 < b1:
                errors.append(f"トラック{t}: {i1} と {i2} の時刻が重なる")
    return errors
