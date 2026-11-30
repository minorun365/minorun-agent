"""パックの指示文の版（リファクタ段階2）。Runtime を出し直さずに、回答・話題・追加調査の指示文と期間限定の催しを差し替える。

正本はこれまでどおり .py（packs/<PACK>/prompts/pack_text.py と agent/prompt.py・topics.py・research.py）。
knowledge/tools/pack_bundle.py build が、組み上がった指示文を agent/pack.json へ書き出す（中身が変わったときだけ built を進める）。
同じ中身を pack_bundle.py publish が S3 の pack/agent/ へ置く。S3 の版の built がイメージの agent/pack.json より新しいときだけ
S3 の値で答え、それ以外（同じ・古い・読めない・壊れている）はコードの中の値をそのまま使う。仕組みは prebaked.py と同じ。
"""

import json
import os
import threading
import time
from pathlib import Path

_PATH = Path(__file__).with_name("pack.json")
_DATA = json.loads(_PATH.read_text()) if _PATH.exists() else {"built": "", "values": {}}
# イメージに入った版を作った時刻（UTC の ISO 文字列。無ければ空＝いちばん古い扱い）
BUILT: str = _DATA.get("built", "")
SOURCE = "image"
# S3 の版へ切り替えたときだけ値が入る。イメージの版のときはコードの中の値を使うので空のまま
VALUES: dict = {}

BUCKET = os.environ.get("KNOWLEDGE_BUCKET", "")
POINTER = "pack/agent/current.json"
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
    """S3 に、いま持っている版より新しいパックの指示文があれば差し替える。確かめるのは入れ物ごとに1分に1回まで。"""
    global VALUES, BUILT, SOURCE, _checked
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
        if data["built"] != pointer["built"] or not isinstance(data["values"], dict):
            raise ValueError("pointer and data disagree")
    except Exception as e:
        print(json.dumps({"pack_refresh_skip": type(e).__name__, "detail": str(e)[:200]}))
        return False
    VALUES, BUILT, SOURCE = data["values"], data["built"], "s3"
    print(json.dumps({"pack_refreshed": BUILT, "keys": sorted(VALUES)}))
    return True


def value(key, default):
    """S3 の版に切り替わっていて、同じ型の値があればそれを、無ければコードの中の値を返す。"""
    v = VALUES.get(key) if SOURCE == "s3" else None
    return v if v is not None and type(v) is type(default) else default
