"""このアプリ専用の推論プロファイル（infra/lib/bedrock-profiles.ts）の一覧。2026-12-04〜

Bedrock の呼び出しは、CloudWatch の AWS/Bedrock にプロファイルの ID（ModelId 次元）で別に載る。
元の推論プロファイル（global.anthropic.claude-sonnet-5-5 など）の値はアカウント全体の合計で、
同じアカウントの別作業（評価・知識づくり・ほかのアプリ）も混ざるので、切り替えたあとは使わない。
"""
import datetime
import threading
import time

import boto3

PREFIX = "minorun-agent-"
# 行き先のモデルの名前の一部 → 監視ページの費用の鍵（usage_page.MODELS）
FAMILIES = (("sonnet", "sonnet"), ("haiku", "haiku"), ("opus", "opus"), ("ergo", "ergo"))
CACHE_SECONDS = 600

_client = None
_cache = {"at": 0.0, "value": None}
_lock = threading.Lock()


def family(profile):
    """プロファイルの行き先のモデルから、費用の鍵（sonnet・haiku・opus・ergo）を返す。分からなければ None"""
    arns = " ".join(m.get("modelArn", "") for m in profile.get("models") or []).lower()
    for part, key in FAMILIES:
        if part in arns:
            return key
    return None


def load(client=None):
    """{費用の鍵: [(プロファイルID, 作った時刻), ...]}。名前が PREFIX で始まる application inference profile だけ"""
    global _client
    with _lock:
        if _cache["value"] is not None and time.time() - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
        if client is None:
            _client = _client or boto3.client("bedrock")
            client = _client
        out, kwargs = {}, {"typeEquals": "APPLICATION", "maxResults": 1000}
        while True:
            res = client.list_inference_profiles(**kwargs)
            for p in res.get("inferenceProfileSummaries", []):
                key = family(p)
                if not p.get("inferenceProfileName", "").startswith(PREFIX) or key is None:
                    continue
                if p.get("status") not in (None, "ACTIVE"):
                    continue
                created = p.get("createdAt") or datetime.datetime.now(datetime.timezone.utc)
                out.setdefault(key, []).append((p["inferenceProfileId"], created))
            if not res.get("nextToken"):
                break
            kwargs["nextToken"] = res["nextToken"]
        _cache.update(at=time.time(), value=out)
        return out


def cutover(profiles, key, zone):
    """その鍵のモデルをプロファイルで数え始める時台（最初に作ったプロファイルの時台）。無ければ None"""
    times = [created for _, created in profiles.get(key, [])]
    if not times:
        return None
    return min(times).astimezone(zone).replace(minute=0, second=0, microsecond=0)


def merge(system, app, cut):
    """時台ごとの値を組む。切り替えの時台より前はアカウント全体（system）、後はプロファイルの合計（app）。
    切り替えの時台は両方が途中までしか無いので足す（その1時間だけ別作業の分が混ざりうる）"""
    if cut is None:
        return dict(system)
    hours = set(system) | set(app)
    out = {}
    for h in hours:
        if h < cut:
            v = system.get(h, 0.0)
        elif h == cut:
            v = system.get(h, 0.0) + app.get(h, 0.0)
        else:
            v = app.get(h, 0.0)
        if v:
            out[h] = v
    return out
