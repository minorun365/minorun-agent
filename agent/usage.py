"""要求ごとのモデル使用量。AWSが返したusageだけを加算し、未取得をゼロ扱いしない。"""
import contextvars
import hashlib
import threading
from pathlib import Path

import pack

from strands.models.anthropic import AnthropicModel
from strands.models.bedrock import BedrockModel

CURRENT = contextvars.ContextVar("turn_usage", default=None)
# Oregon / Global / Standard、2026-10-26確認。100万トークンあたりUSD。
# Claude API（claude-sonnet-5-5）は Max プランの API クレジットで払う。単価は Bedrock と同じ（2026-11-13 確認）
RATES = {
    "global.anthropic.claude-sonnet-5-5": (2, 10, .10, 2.50),
    "global.anthropic.claude-haiku-5-5": (.10, .50, .01, .125),
    "claude-sonnet-5-5": (2, 10, .10, 2.50),
    "claude-haiku-5-5": (.10, .50, .01, .125),
    # Amazon Ergo（US の推論プロファイル。2026-12-02 モデルカードで確認。キャッシュ書き込みは30分の TTL）
    "us.amazon.ergo-1.0": (1.10, 3.30, .033, 1.375),
    "global.amazon.ergo-1.0": (1, 3, .03, 1.25),
}
KEYS = ("inputTokens", "outputTokens", "cacheReadInputTokens", "cacheWriteInputTokens")
REVISION = hashlib.sha256(b"".join(p.name.encode() + p.read_bytes()
    for p in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()[:16]


class Ledger:
    def __init__(self):
        self.calls = []
        self.condition = threading.Condition()
        self.pending = 0
        self.prebaked = False  # 事前回答はモデルを呼ばないので、呼び出しが無くても費用0で確定する

    def begin(self):
        with self.condition:
            self.pending += 1

    def end(self, model, phase, usage, error=False):
        valid = isinstance(usage, dict) and all(
            type(usage.get(k)) is int and usage[k] >= 0 for k in KEYS[:2])
        tokens = {k: usage.get(k, 0) for k in KEYS} if valid else None
        valid = valid and all(type(v) is int and v >= 0 for v in tokens.values())
        row = {"model": model, "phase": phase, "error": error, "usage_available": bool(valid)}
        if valid:
            row["tokens"] = tokens
            if model in RATES:
                row["usd"] = sum(tokens[k] * rate for k, rate in zip(KEYS, RATES[model])) / 1_000_000
        with self.condition:
            self.calls.append(row)
            self.pending -= 1
            self.condition.notify_all()

    def snapshot(self, timeout=90):
        with self.condition:
            self.condition.wait_for(lambda: self.pending == 0, timeout=timeout)
            calls = list(self.calls)
            complete = self.pending == 0 and (bool(calls) or self.prebaked) and all("usd" in c for c in calls)
            # 指示文を S3 のパックの版で答えたかと、その版（agent/pack.py）。code_revision はイメージの .py だけを表すので別に残す
            return {"schema": 1, "code_revision": REVISION, "pack": {"source": pack.SOURCE, "built": pack.BUILT}, "pricing_date": "2026-10-26",
                    "scope": "runtime_model_calls", "complete": complete, "pending_calls": self.pending,
                    "known_usd": sum(c.get("usd", 0) for c in calls),
                    "usd": sum(c["usd"] for c in calls) if complete else None,
                    "calls": calls}


PHASE = contextvars.ContextVar("usage_phase", default="answer")


class _Metered:
    """モデル呼び出し1回ごとに、返ってきた使用量を質問の台帳へ足す。"""

    # 最初の出来事の前に断られた呼び出しは課金されない。Claude API は断られたら Bedrock へ回すので、
    # その1回を「費用0」で記録し、質問の費用を未確定にしない
    free_when_refused = False

    async def stream(self, *args, **kwargs):
        ledger = CURRENT.get()
        if ledger:
            ledger.begin()
        usage, failed, started = None, False, False
        try:
            async for event in super().stream(*args, **kwargs):
                started = True
                if "usage" in event.get("metadata", {}):
                    usage = event["metadata"]["usage"]
                yield event
        except BaseException:
            failed = True
            if not started and self.free_when_refused:
                usage = {"inputTokens": 0, "outputTokens": 0}
            raise
        finally:
            if ledger:
                ledger.end(self.config["model_id"], PHASE.get(), usage, failed)


class MeteredModel(_Metered, BedrockModel):
    """Bedrock の呼び出し。送る直前の modelId だけを、このアプリ専用の推論プロファイルに替える。
    設定の model_id は元のモデル名のまま残す（Strands は名前に claude が入るかで自動キャッシュを決め、記録と単価も名前で引くため）"""

    def format_request(self, *args, **kwargs):
        from settings import bedrock_id
        request = super().format_request(*args, **kwargs)
        request["modelId"] = bedrock_id(request["modelId"])
        return request


class MeteredAnthropicModel(_Metered, AnthropicModel):
    free_when_refused = True
