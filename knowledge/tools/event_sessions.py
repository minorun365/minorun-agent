"""AI Builders Day 2026（12/19）の時間割を検査する・本番へ置く（エージェントの道具 get_event_sessions が読む）。

  python3 knowledge/tools/event_sessions.py check            # 件数・時刻の重なり・欠け・予習の出典を検査（AWS を呼ばない）
  uv run --with boto3 python knowledge/tools/event_sessions.py publish   # S3 の announcements/ai-builders-day.json へ置く

正本は packs/minorun/data/ai-builders-day.json。告知ページ（connpass）の時間割が変わったら正本を直し、
check → node packs/build.mjs（イメージの写し agent/ai_builders_day.json を作り直す）→ publish の順に流す。
publish すると、動いている Runtime は1分以内に S3 の版で答える（Runtime の出し直しは要らない）。
"""
import argparse
import collections
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent"))
from event_schedule import TRACKS, minutes, validate  # noqa: E402

SOURCE = ROOT / "packs/minorun/data/ai-builders-day.json"
KEY = "announcements/ai-builders-day.json"
EXPECTED_SESSIONS = 27  # 2026-12-16 の告知ページの数（キーノートは program 側）


def check(data, expected=EXPECTED_SESSIONS):
    """不備の一覧と、件数の要約を返す。"""
    errors = validate(data)
    sessions = data.get("sessions") or []
    if expected and len(sessions) != expected:
        errors.append(f"セッションが{len(sessions)}件（告知ページは{expected}件）")
    by_track = collections.Counter(s.get("track") for s in sessions)
    # 時間帯ごとに、どのトラックが空いているか（告知ページで空いている枠と一致しているかを人が見るため）
    starts = sorted({s["start"] for s in sessions if s.get("start")}, key=minutes)
    gaps = []
    for st in starts:
        t = minutes(st)
        busy = {s["track"] for s in sessions if minutes(s["start"]) <= t < minutes(s["end"])}
        empty = [tr for tr in TRACKS if tr not in busy]
        if empty:
            gaps.append(f"{st} は {'・'.join(empty)} に回が無い")
    prep = sum(1 for s in sessions if s.get("prep"))
    unverified = [p["term"] for s in sessions for p in s.get("prep", []) if p.get("unverified")]
    summary = {"sessions": len(sessions), "tracks": dict(sorted(by_track.items())), "program": len(data.get("program", [])),
               "with_prep": prep, "unverified_prep": unverified, "empty_slots": gaps}
    return errors, summary


def publish(body):
    import boto3
    session = boto3.Session(region_name="us-west-2")
    bucket = f"minorun-agent-knowledge-{session.client('sts').get_caller_identity()['Account']}"
    session.client("s3").put_object(Bucket=bucket, Key=KEY, Body=body, ContentType="application/json")
    print(f"s3://{bucket}/{KEY} に置きました（{len(body)} バイト）。Runtime は1分以内にこの版で答えます")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "publish"])
    ap.add_argument("--file", default=str(SOURCE))
    ap.add_argument("--expected", type=int, default=EXPECTED_SESSIONS, help="告知ページのセッション数（0 で数えない）")
    args = ap.parse_args()
    data = json.loads(Path(args.file).read_text())
    errors, summary = check(data, args.expected)
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if errors:
        print("止めました:\n- " + "\n- ".join(errors))
        sys.exit(1)
    if args.cmd == "publish":
        publish(json.dumps(data, ensure_ascii=False, indent=1).encode())


if __name__ == "__main__":
    main()
