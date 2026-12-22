"""Claude API のクレジットの台帳（回答側の agent/credit.py と同じ表を読み書きする）。

スライド作成機能の書き直し（handler.ask_model）は、回答と同じく claude_credits のクレジットを期限の近い順に使う。
クレジットが尽きたら credit#off#<名前>#<期限> を立て、回答・スライド作成のどちらも以後そのクレジットを飛ばす（2026-11-29）。
Harness の道（AgentCore Identity の API キー）は、キーを作ったときだけ Claude API を使う（いまは作っていないので Bedrock）。
スライド作成機能が Claude API で払った額は credit#slides#<期> に足し、監視ページの集計に使う。
"""

import datetime
import json
import os
import time

import boto3

REGION = os.environ.get("AWS_REGION", "us-west-2")
QUOTA_TABLE = os.environ.get("SLIDES_TABLE", "")
LOG_TABLE = os.environ.get("CONVERSATION_TABLE", "")
KEY_ARN = os.environ.get("CLAUDE_API_KEY_ARN", "")
# クレジットが戻る日（毎月この日の日本時間0時から次の期）。Claude Console で確かめた日に合わせる
RESET_DAY = max(1, min(28, int(os.environ.get("CREDIT_RESET_DAY", "1"))))
CACHE_SECONDS = 300
JST = datetime.timezone(datetime.timedelta(hours=9))

# Opus 5.5 の Claude API の単価（100万トークンあたりのドル）。キャッシュの書き込みは入力の1.25倍、読み出しは $0.20
PRICE = {"input": 4.0, "output": 20.0, "cache_read": 0.20, "cache_write": 5.0}

ddb = boto3.client("dynamodb", region_name=REGION)


def period_start(now=None):
    """今の期の始まり（日本時間）。RESET_DAY より前の日なら先月の RESET_DAY から"""
    now = (now or datetime.datetime.now(JST)).astimezone(JST)
    start = now.replace(day=RESET_DAY, hour=0, minute=0, second=0, microsecond=0)
    if now < start:  # 先月のその日（月の1日から1日戻ると先月の末日）
        start = (start.replace(day=1) - datetime.timedelta(days=1)).replace(day=RESET_DAY)
    return start


def period_key(now=None):
    return period_start(now).strftime("%Y-%m-%d")


def usd_of(usage):
    """Harness の metadata の usage（inputTokens など）からドルを出す"""
    return (usage.get("inputTokens", 0) * PRICE["input"] + usage.get("outputTokens", 0) * PRICE["output"]
            + usage.get("cacheReadInputTokens", 0) * PRICE["cache_read"]
            + usage.get("cacheWriteInputTokens", 0) * PRICE["cache_write"]) / 1e6


def _answers_usd(since):
    """会話の表から、期の始まり以降に Claude API で払った回答の額を足す（表に日付の索引が無いので全件を読む）"""
    if not LOG_TABLE:
        return 0.0
    total, kwargs = 0.0, {
        "TableName": LOG_TABLE, "ProjectionExpression": "#u.#c",
        "FilterExpression": "#t >= :s",
        "ExpressionAttributeNames": {"#u": "usage", "#c": "calls", "#t": "created_at"},
        "ExpressionAttributeValues": {":s": {"S": since.isoformat(timespec="seconds")}}}
    while True:
        page = ddb.scan(**kwargs)
        for item in page["Items"]:
            for call in item.get("usage", {}).get("M", {}).get("calls", {}).get("L", []):
                c = call.get("M", {})
                model, usd = c.get("model", {}).get("S", ""), c.get("usd", {}).get("N")
                if model.startswith("claude-") and usd:
                    total += float(usd)
        if "LastEvaluatedKey" not in page:
            return total
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def _get(pk):
    if not QUOTA_TABLE:
        return {}
    return ddb.get_item(TableName=QUOTA_TABLE, Key={"pk": {"S": pk}}, ConsistentRead=True).get("Item") or {}


def _expires(days=70):
    return {"N": str(int(time.time()) + days * 86400)}


def add_slides(usd, now=None):
    """スライド作成機能が Claude API で払った額を台帳に足す"""
    if QUOTA_TABLE and usd > 0:
        ddb.update_item(TableName=QUOTA_TABLE, Key={"pk": {"S": f"credit#slides#{period_key(now)}"}},
                        UpdateExpression="ADD usd :u SET expires = :e",
                        ExpressionAttributeValues={":u": {"N": f"{usd:.6f}"}, ":e": _expires()})


_SEEN = {}  # クレジットの鍵 → (読んだ時刻, 止めた印があるか)


def is_off(credit):
    """このクレジットに止めた印があるか（agent/credit.py と同じ鍵）。入れ物の中で5分に1回だけ台帳を読む"""
    if not QUOTA_TABLE:
        return False
    at, off = _SEEN.get(credit["key"], (-1e9, False))
    if time.monotonic() - at < CACHE_SECONDS:
        return off
    try:
        off = bool(_get(f"credit#off#{credit['key']}"))
    except Exception as e:
        print(json.dumps({"credit_meter": "unavailable", "reason": type(e).__name__}))
        off = False
    _SEEN[credit["key"]] = (time.monotonic(), off)
    return off


def switch_off(credit, reason):
    """クレジット切れを受けたら、そのクレジットに止めた印を立てる（期限の1日後に表から消える）"""
    _SEEN[credit["key"]] = (time.monotonic(), True)
    if not QUOTA_TABLE:
        return
    expires = int(min(credit["expires_at"].timestamp(), time.time() + 70 * 86400) + 86400)
    try:
        ddb.put_item(TableName=QUOTA_TABLE, Item={"pk": {"S": f"credit#off#{credit['key']}"}, "reason": {"S": reason[:200]},
                                                  "at": {"N": str(time.time())}, "expires": {"N": str(expires)}})
    except Exception as e:
        print(json.dumps({"credit_ledger": "switch_off_failed", "reason": type(e).__name__}))


_KEY = {}


def key_ready():
    """Claude API のキー（AgentCore Identity の API キー資格情報）が作ってあるか。入れ物の中で1回だけ確かめる"""
    if "ok" not in _KEY:
        try:
            name = KEY_ARN.rsplit("/", 1)[-1]
            boto3.client("bedrock-agentcore-control", region_name=REGION).get_api_key_credential_provider(name=name)
            _KEY["ok"] = True
        except Exception as e:
            print(json.dumps({"credit_key": "missing", "reason": type(e).__name__}))
            _KEY["ok"] = False
    return _KEY["ok"]


def route(now=None):
    """Harness の1本を Claude API（"api"）で作るか、Bedrock（"bedrock"）で作るか。理由も返す。
    Claude API で止まったら Harness の側で Bedrock に切り替えて続きを書かせる（harness.run）"""
    if not KEY_ARN or not key_ready():
        return "bedrock", "no_api_key"
    return "api", "api_key"
