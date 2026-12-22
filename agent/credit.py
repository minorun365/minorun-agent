"""Claude API のクレジットの台帳（スライド作成機能の slides/credit.py と同じ表を読み書きする）。

クレジット（claude_credits.CREDITS の1件）が尽きたら、そのクレジットに止めた印 credit#off#<名前>#<期限> を立てる。
印はほかの入れ物（回答・スライド作成）も読み、そのクレジットを飛ばして次の期限のクレジットへ移る。
期限の値まで鍵に入れるので、同じ組織に新しいクレジットが付いて CLAUDE_CREDITS の期限を書き換えれば、古い印は効かなくなる。
台帳は回数の表（SLIDES_TABLE）。読めないときは止めない（本当に尽きていれば 402 で次へ回る）。
"""

import json
import os
import time

REGION = os.environ.get("AWS_REGION", "us-west-2")
QUOTA_TABLE = os.environ.get("SLIDES_TABLE", "")
CACHE_SECONDS = 300

_ddb = {}


def _client():
    if "c" not in _ddb:
        import boto3
        _ddb["c"] = boto3.client("dynamodb", region_name=REGION)
    return _ddb["c"]


_SEEN = {}  # クレジットの鍵 → (読んだ時刻, 止めた印があるか)


def is_off(credit):
    """このクレジットに止めた印があるか。入れ物の中で5分に1回だけ台帳を読む"""
    if not QUOTA_TABLE:
        return False
    at, off = _SEEN.get(credit["key"], (-1e9, False))
    if time.monotonic() - at < CACHE_SECONDS:
        return off
    try:
        off = bool(_client().get_item(TableName=QUOTA_TABLE, Key={"pk": {"S": f"credit#off#{credit['key']}"}},
                                      ConsistentRead=True).get("Item"))
    except Exception as e:
        print(json.dumps({"credit_meter": "unavailable", "reason": type(e).__name__}), flush=True)
        off = False
    _SEEN[credit["key"]] = (time.monotonic(), off)
    if off:
        print(json.dumps({"model_route": "credit_gate", "credit": credit["name"], "reason": "switched_off"}), flush=True)
    return off


def switch_off(credit, reason):
    """クレジット切れを受けたら、そのクレジットに止めた印を立てる（期限の1日後に表から消える）"""
    _SEEN[credit["key"]] = (time.monotonic(), True)
    if not QUOTA_TABLE:
        return
    expires = int(min(credit["expires_at"].timestamp(), time.time() + 70 * 86400) + 86400)
    try:
        _client().put_item(TableName=QUOTA_TABLE, Item={
            "pk": {"S": f"credit#off#{credit['key']}"}, "reason": {"S": reason[:200]},
            "at": {"N": str(time.time())}, "expires": {"N": str(expires)}})
    except Exception as e:
        print(json.dumps({"credit_ledger": "switch_off_failed", "reason": type(e).__name__}), flush=True)
