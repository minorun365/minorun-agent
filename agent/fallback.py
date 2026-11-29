"""回答のモデルを Claude API 優先で呼び、使えないときは次のクレジット、最後は Bedrock へ切り替える。

Claude API の費用はクレジット（Max プランや Team プランに付く API クレジット）で払う。使えるクレジットは
claude_credits.CREDITS に期限の近い順に並び、期限の近いものから使う（2026-11-29 みのるん指示）。
あるクレジットが尽きる・期限が切れる・ID 連携が拒まれると Claude API は 402 / 400（残高不足）/ 401 / 403 を返すので、
この入れ物（Runtime のプロセス）ではそのクレジットを以後使わず、同じ呼び出しのうちに次のクレジットで呼び直す。
クレジット切れなら台帳にも印を立て、ほかの入れ物も最初からそのクレジットを飛ばす。
混雑（429・529・5xx・通信の失敗）はその1回だけ Bedrock へ回し、少し待ってから Claude API へ戻す。

切り替えは、1回のモデル呼び出しで最初の出来事を返す前に失敗したときだけ行う。途中まで返した後の失敗は、
これまでの Bedrock と同じく質問全体の失敗として扱う（返しかけの文に別のモデルの続きを足さない）。
"""

import os
import time

import anthropic
import httpx

import claude_credits
import credit
from strands.models.model import Model
from strands.types.exceptions import ContextWindowOverflowException, ModelThrottledException

ENABLED = os.environ.get("ANTHROPIC_PRIMARY", "on") == "on" and bool(claude_credits.CREDITS)
RETRY_AFTER_BUSY = 60  # 混雑で Bedrock へ回したあと、Claude API へ戻すまでの秒数
# 最初の出来事が届くまでの待ち。Claude API は応答中も ping を送るので、読み取りの間隔は60秒あれば足りる
TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=5.0)

# 呼び直す相手の数の上限（クレジットの数より多く回らない）
_MAX_TRIES = max(1, len(claude_credits.CREDITS))


class _State:
    """この入れ物で Claude API を使えるか。会話ごとに入れ物が分かれるので、プロセスの中だけで持つ。"""

    disabled_reason = None if ENABLED else "switched_off"
    busy_until = 0.0


_is_permanent = claude_credits.is_permanent
_is_out_of_credit = claude_credits.is_out_of_credit


def current():
    """いま使うクレジット（無ければ None）"""
    if _State.disabled_reason:
        return None
    return claude_credits.pick(credit.is_off)


def _drop(c, error, **fields):
    """待っても直らない失敗。この入れ物ではそのクレジットを以後使わない（クレジット切れなら台帳にも残す）"""
    claude_credits.kill(c, type(error).__name__)
    claude_credits.log("disabled", c, reason=type(error).__name__, detail=str(error)[:300], **fields)
    if _is_out_of_credit(error):
        credit.switch_off(c, f"answers:{type(error).__name__}")


def _is_transient(error):
    """混雑・一時的な障害か（Bedrock へ回せば答えられる見込みがある）。"""
    if isinstance(error, (ModelThrottledException, anthropic.APIConnectionError, anthropic.APITimeoutError,
                          anthropic.RateLimitError, anthropic.InternalServerError, httpx.HTTPError)):
        return True
    return isinstance(error, anthropic.APIStatusError) and error.status_code >= 500


_CREDS = {}


def credentials(c):
    """回答と補助で、クレジットごとに1つの通行証を使い回す（交換を入れ物ごとに1回で済ませる）。"""
    if c["key"] not in _CREDS:
        _CREDS[c["key"]] = claude_credits.credentials(c)
    return _CREDS[c["key"]]


class FallbackModel(Model):
    """primary（Claude API）を期限の近いクレジットから順に呼び、全部だめなら fallback（Bedrock）で答える。

    primary はクレジットごとに最初に使うときに作る（使わない入れ物で認証の準備をしない）。
    """

    def __init__(self, make_primary, fallback):
        self._make_primary = make_primary
        self._primary = {}
        self.fallback = fallback

    # Strands が設定を読むときは Bedrock 側を見せる（切り替わっても会話の作り直しが起きないように）
    def update_config(self, **model_config):
        self.fallback.update_config(**model_config)

    def get_config(self):
        return self.fallback.get_config()

    def structured_output(self, output_model, prompt, system_prompt=None, **kwargs):
        return self.fallback.structured_output(output_model, prompt, system_prompt=system_prompt, **kwargs)

    def _next_primary(self):
        """次に呼ぶ (クレジット, 部品)。使えるクレジットが無い・混雑で待っている間は None"""
        if time.monotonic() < _State.busy_until:
            return None
        for _ in range(_MAX_TRIES):
            c = current()
            if c is None:
                return None
            if c["key"] not in self._primary:
                try:
                    self._primary[c["key"]] = self._make_primary(credentials(c))
                except Exception as e:  # 認証の準備に失敗したクレジットは、この入れ物では使わない
                    claude_credits.kill(c, "credentials_unavailable")
                    claude_credits.log("disabled", c, reason="credentials_unavailable", detail=type(e).__name__)
                    continue
            return c, self._primary[c["key"]]
        return None

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        for _ in range(_MAX_TRIES):
            nxt = self._next_primary()
            if nxt is None:
                break
            c, primary = nxt
            started = False
            try:
                async for event in primary.stream(messages, tool_specs, system_prompt, **kwargs):
                    started = True
                    yield event
                return
            except ContextWindowOverflowException:
                raise  # 会話の要約で直す失敗。Bedrock でも同じく溢れる
            except Exception as e:
                if started:
                    raise
                if _is_permanent(e):
                    _drop(c, e)
                    continue  # 次のクレジットで呼び直す
                _State.busy_until = time.monotonic() + RETRY_AFTER_BUSY
                # 想定外の失敗（要求の形の不一致など）も、利用者には Bedrock で答える。原因はログで追う
                claude_credits.log("busy" if _is_transient(e) else "unexpected", c,
                                   reason=type(e).__name__, detail=str(e)[:300])
                break
        async for event in self.fallback.stream(messages, tool_specs, system_prompt, **kwargs):
            yield event


class _Aux:
    """補助の1往復（話題の判定・要約）の Claude API の状態。混雑の待ちは回答と分けて持つ。"""

    clients = {}
    busy_until = 0.0


def _aux_client(c):
    if c["key"] not in _Aux.clients:
        _Aux.clients[c["key"]] = anthropic.Anthropic(credentials=credentials(c), max_retries=0, timeout=TIMEOUT)
    return _Aux.clients[c["key"]]


def warm_up(model_id):
    """最初の質問の前に Claude API の通行証を取っておく。会話ごとに入れ物が新しく立つので、
    これが無いと補助の初回（次の質問の候補など）が交換を待って、回答の後の1秒の待ちに間に合わない。
    トークン数を数える窓口は費用がかからない。失敗しても Claude API は止めない（本番の呼び出しで判断する）。"""
    c = current()
    if c is None:
        return
    _aux_client(c).messages.count_tokens(model=model_id, messages=[{"role": "user", "content": "ping"}])


def ask_text(model_id, system, text, max_tokens, effort):
    """補助の1往復を Claude API で聞く。使えないときは None を返し、呼び出し側が Bedrock で聞く。

    返すのは (本文, Bedrock と同じ形の使用量)。待っても直らない失敗は回答と同じくそのクレジットを止めて次で聞き直し、
    混雑や想定外の失敗は補助の側だけ60秒 Bedrock へ回す。
    """
    if time.monotonic() < _Aux.busy_until:
        return None
    for _ in range(_MAX_TRIES):
        c = current()
        if c is None:
            return None
        try:
            msg = _aux_client(c).messages.create(
                model=model_id, system=system, max_tokens=max_tokens,
                messages=[{"role": "user", "content": text}], output_config={"effort": effort})
        except Exception as e:
            if _is_permanent(e):
                _drop(c, e, part="aux")
                continue
            _Aux.busy_until = time.monotonic() + RETRY_AFTER_BUSY
            claude_credits.log("busy" if _is_transient(e) else "unexpected", c,
                               reason=type(e).__name__, detail=str(e)[:300], part="aux")
            return None
        u = msg.usage
        tokens = {"inputTokens": u.input_tokens, "outputTokens": u.output_tokens,
                  "cacheReadInputTokens": u.cache_read_input_tokens or 0,
                  "cacheWriteInputTokens": u.cache_creation_input_tokens or 0}
        return "".join(b.text for b in msg.content if b.type == "text"), tokens
    return None


def anthropic_model(model_class, model_id, max_tokens, effort, cache_config):
    """Claude API 用の部品を作る関数を返す。設定は Bedrock 側と揃える（考える量・上限・キャッシュ）。"""
    def make(creds):
        return model_class(
            client_args={"credentials": creds, "max_retries": 0, "timeout": TIMEOUT},
            model_id=model_id, max_tokens=max_tokens, cache_config=cache_config,
            params={"output_config": {"effort": effort}})
    return make
