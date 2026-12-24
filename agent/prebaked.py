"""用意した質問の事前回答。質問が完全に一致したら、モデルを呼ばずに作っておいた回答を流す。

正本は packs/minorun/knowledge/prebaked/<topic>.json（Claude Code が知識のまとめを読んで書く）。
knowledge/tools/prebaked.py build が、知識の指紋が今と一致する話題だけをこのフォルダの prebaked.json へ写す。
同じ中身を knowledge/tools/prebaked.py publish が S3 へ置く。イメージに入った版と S3 の版のうち、作った時刻（built）が
新しい方を使うので、回答を直すだけなら Runtime を出し直さなくてよい。S3 を読めないときはイメージの版で答え続ける。
深掘りの回答は親の質問に結び付けてあり、同じ会話で親を事前回答で答えた直後だけ使う。
"""

import asyncio
import datetime
import json
import os
import random
import threading
import time
from pathlib import Path

import after_event

JST = datetime.timezone(datetime.timedelta(hours=9))
_PATH = Path(__file__).with_name("prebaked.json")
_DATA = json.loads(_PATH.read_text()) if _PATH.exists() else {"first": {}, "follow": {}}
FIRST: dict = _DATA["first"]
FOLLOW: dict = _DATA["follow"]
# いま持っている版を作った時刻（UTC の ISO 文字列。古い形式のファイルには無いので空＝いちばん古い扱い）と出どころ
BUILT: str = _DATA.get("built", "")
SOURCE = "image"

BUCKET = os.environ.get("KNOWLEDGE_BUCKET", "")
POINTER = "pack/prebaked/current.json"
CHECK_EVERY = 60
_lock = threading.Lock()
_checked = 0.0
_s3 = None


def _client():
    global _s3
    if _s3 is None:
        import boto3
        from botocore.config import Config
        # 回答の手前で呼ぶので、S3 が遅いときは早めに諦めてイメージの版で答える
        _s3 = boto3.client("s3", region_name=os.environ.get("AWS_REGION", "us-west-2"),
                           config=Config(connect_timeout=1, read_timeout=3, retries={"max_attempts": 1}))
    return _s3


def refresh(client=None, now=None):
    """S3 に、いま持っている版より新しい事前回答があれば差し替える。確かめるのは入れ物ごとに1分に1回まで。"""
    global FIRST, FOLLOW, BUILT, SOURCE, _checked
    if not BUCKET:
        return False
    now = time.monotonic() if now is None else now
    with _lock:
        if _checked and now - _checked < CHECK_EVERY:
            return False
        _checked = now
    try:
        s3 = client or _client()
        pointer = json.loads(s3.get_object(Bucket=BUCKET, Key=POINTER)["Body"].read())
        if pointer["built"] <= BUILT:
            return False
        data = json.loads(s3.get_object(Bucket=BUCKET, Key=pointer["key"])["Body"].read())
        if data["built"] != pointer["built"] or not isinstance(data["first"], dict) or not isinstance(data["follow"], dict):
            raise ValueError("pointer and data disagree")
    except Exception as e:
        print(json.dumps({"prebaked_refresh_skip": type(e).__name__, "detail": str(e)[:200]}))
        return False
    FIRST, FOLLOW, BUILT, SOURCE = data["first"], data["follow"], data["built"], "s3"
    print(json.dumps({"prebaked_refreshed": BUILT, "first": len(FIRST), "follow": len(FOLLOW)}))
    return True

# いまの用意した質問の回答（10/25〜10/26 の実測）は、最初の文字まで中央値4.0秒・約90字/秒で流れていた。
FIRST_TEXT = (3.2, 4.8)
CHARS_PER_SEC = 90


def _fresh(item, today):
    # 出発前のイベントの日付など、過ぎると古くなる回答は until の日まで使う
    return not item.get("until") or today <= item["until"]


def lookup(question, parent=None, today=None):
    """1問目の事前回答か、直前の事前回答に続く深掘りの回答。無い・期限切れなら None。"""
    today = today or datetime.datetime.now(JST).date().isoformat()
    item = None
    if question in FIRST:
        item = {"kind": "first", "q": question, **FIRST[question]}
    elif parent and f"{parent}\n{question}" in FOLLOW:
        item = {"kind": "follow", "q": question, "topic": FIRST[parent]["topic"], **FOLLOW[f"{parent}\n{question}"]}
    return item if item and _fresh(item, today) else None


def suggestions(item, rng=random, now=None):
    """深掘り4つから2つと、別の話題の用意した質問1つ。会期後の別の話題は、現地の話題を外した中から選ぶ。"""
    picks = rng.sample(item["next"], min(2, len(item["next"])))
    others = [q for q, v in FIRST.items() if v["topic"] != item["topic"]]
    if after_event.active(now):
        others = [q for q in others if after_event.offered(q, FIRST[q]["topic"])]
    return picks + ([rng.choice(others)] if others else [])


def judged(item, current):
    """話題の判定。1問目は用意した見出しで始め、深掘りは同じ話題のまま。"""
    if item["kind"] == "follow" or (current and current == item.get("heading")):
        return {"decision": "same", "heading": current, "back_index": None}
    return {"decision": "new", "heading": item["heading"], "back_index": None}


def _chunks(text, rng):
    i = 0
    while i < len(text):
        n = rng.randint(3, 8)
        yield text[i:i + n]
        i += n


async def play(item, rng=random, sleep=asyncio.sleep):
    """本番の回答と同じ速さで流す。待ち時間は少しぶれさせ、毎回同じ秒数にしない。"""
    first_text = rng.uniform(*FIRST_TEXT)
    gaps = [rng.uniform(0.3, 0.8)] + [rng.uniform(1.0, 1.8) for _ in item["tools"][1:]]
    for name, gap in zip(item["tools"], gaps):
        await sleep(gap)
        first_text -= gap
        yield {"type": "tool", "name": name}
    await sleep(max(first_text, 0.5))
    for piece in _chunks(item["answer"], rng):
        yield {"type": "text", "text": piece}
        await sleep(len(piece) / CHARS_PER_SEC * rng.uniform(0.7, 1.3))
