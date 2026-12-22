import datetime
import unittest
from unittest import mock

import anthropic
import httpx
from strands.types.exceptions import ContextWindowOverflowException

import claude_credits
import credit
import fallback
import usage

UTC = datetime.timezone.utc


def _error(cls, status, message, kind):
    response = httpx.Response(status, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    return cls(message, response=response, body={"type": "error", "error": {"type": kind, "message": message}})


CREDIT = lambda: _error(anthropic.BadRequestError, 400,  # noqa: E731
                        "Your credit balance is too low to access the Anthropic API.", "invalid_request_error")
BILLING = lambda: _error(anthropic.APIStatusError, 402, "billing problem", "billing_error")  # noqa: E731
AUTH = lambda: _error(anthropic.AuthenticationError, 401, "invalid x-api-key", "authentication_error")  # noqa: E731
OVERLOADED = lambda: _error(anthropic.InternalServerError, 529, "Overloaded", "overloaded_error")  # noqa: E731
RATE = lambda: _error(anthropic.RateLimitError, 429, "rate limited", "rate_limit_error")  # noqa: E731


def _credits(*names_and_expiry):
    """(名前, 期限の ISO) の並びから CREDITS を作る（期限の近い順に並べ直されることも確かめる）"""
    import json
    env = {"CLAUDE_CREDITS": json.dumps([{"name": n, "org": f"org-{n}", "rule": f"fdrl_{n}", "svac": f"svac_{n}",
                                           "expires": e} for n, e in names_and_expiry])}
    return claude_credits.load(env)


TWO = _credits(("late", "2099-12-15T09:00:00+09:00"), ("soon", "2099-12-03T09:00:00+09:00"))


class Fake:
    def __init__(self, name, error=None, after=0):
        self.name, self.error, self.after, self.calls = name, error, after, 0
        self.config = {"model_id": name}

    async def stream(self, *args, **kwargs):
        self.calls += 1
        for i in range(2):
            if self.error and i == self.after:
                raise self.error
            yield {"contentBlockDelta": {"delta": {"text": f"{self.name}{i}"}}}
        if self.error and self.after >= 2:
            raise self.error


async def _collect(model):
    return [e["contentBlockDelta"]["delta"]["text"] async for e in model.stream([])]


class _Base:
    credits = TWO

    def setUp(self):
        patches = [
            mock.patch.multiple(fallback._State, disabled_reason=None, busy_until=0.0),
            mock.patch.multiple(fallback._Aux, clients={}, busy_until=0.0),
            mock.patch.object(claude_credits, "CREDITS", list(self.credits)),
            mock.patch.object(claude_credits, "DEAD", {}),
            mock.patch.object(fallback, "_MAX_TRIES", max(1, len(self.credits))),
            mock.patch.object(credit, "is_off", return_value=False),
            mock.patch.object(credit, "switch_off"),
            # 通行証の代わりにクレジットの名前を渡し、どのクレジットの部品かを見分ける
            mock.patch.object(fallback, "credentials", side_effect=lambda c: c["name"]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)


class Order(_Base, unittest.TestCase):
    def test_credits_are_sorted_by_expiry(self):
        self.assertEqual([c["name"] for c in TWO], ["soon", "late"])

    def test_expired_and_switched_off_credits_are_skipped(self):
        now = datetime.datetime(2099, 12, 5, tzinfo=UTC)
        self.assertEqual(claude_credits.pick(now=now)["name"], "late")
        self.assertEqual(claude_credits.pick(lambda c: c["name"] == "soon")["name"], "late")
        self.assertIsNone(claude_credits.pick(lambda c: True))

    def test_legacy_single_rule_still_works(self):
        got = claude_credits.load({"CLAUDE_WIF_RULE_ID": "fdrl_x", "CLAUDE_WIF_ORGANIZATION_ID": "org"})
        self.assertEqual([(c["name"], c["rule"]) for c in got], [("default", "fdrl_x")])
        self.assertEqual(claude_credits.load({}), [])

    def test_new_grant_gets_a_new_ledger_key(self):
        a = _credits(("max", "2099-12-03T09:00:00+09:00"))[0]
        b = _credits(("max", "2100-01-03T09:00:00+09:00"))[0]
        self.assertNotEqual(a["key"], b["key"])


class Route(_Base, unittest.IsolatedAsyncioTestCase):
    def model(self, by_credit):
        return fallback.FallbackModel(lambda name: by_credit[name], Fake("bedrock"))

    async def test_uses_the_soonest_credit_first(self):
        soon, late = Fake("soon"), Fake("late")
        m = self.model({"soon": soon, "late": late})
        self.assertEqual(await _collect(m), ["soon0", "soon1"])
        self.assertEqual((late.calls, m.fallback.calls), (0, 0))

    async def test_out_of_credit_moves_to_the_next_credit_within_the_same_call(self):
        for make in (CREDIT, BILLING, AUTH):
            with self.subTest(make=make):
                claude_credits.DEAD.clear()
                soon, late = Fake("soon", make()), Fake("late")
                m = self.model({"soon": soon, "late": late})
                self.assertEqual(await _collect(m), ["late0", "late1"])
                self.assertEqual(await _collect(m), ["late0", "late1"])
                self.assertEqual(soon.calls, 1)  # 2回目は尽きたクレジットを呼ばない
                self.assertEqual(m.fallback.calls, 0)

    async def test_out_of_credit_marks_the_ledger_but_auth_error_does_not(self):
        m = self.model({"soon": Fake("soon", CREDIT()), "late": Fake("late")})
        await _collect(m)
        credit.switch_off.assert_called_once()
        self.assertEqual(credit.switch_off.call_args.args[0]["name"], "soon")
        credit.switch_off.reset_mock()
        claude_credits.DEAD.clear()
        m = self.model({"soon": Fake("soon", AUTH()), "late": Fake("late")})
        await _collect(m)
        credit.switch_off.assert_not_called()

    async def test_all_credits_gone_uses_bedrock(self):
        m = self.model({"soon": Fake("soon", CREDIT()), "late": Fake("late", BILLING())})
        self.assertEqual(await _collect(m), ["bedrock0", "bedrock1"])
        self.assertEqual(await _collect(m), ["bedrock0", "bedrock1"])
        self.assertEqual(m.fallback.calls, 2)

    async def test_federation_rejected_is_permanent_but_outage_is_not(self):
        rejected = anthropic.WorkloadIdentityError("Token exchange failed (HTTP 400): federation rule mismatch")
        outage = anthropic.WorkloadIdentityError("Token exchange failed (HTTP 503): unavailable")
        self.assertTrue(fallback._is_permanent(rejected))
        self.assertFalse(fallback._is_permanent(outage))

    async def test_busy_falls_back_once_then_returns(self):
        for make in (OVERLOADED, RATE, lambda: anthropic.APIConnectionError(request=httpx.Request("POST", "https://x"))):
            with self.subTest(make=make):
                fallback._State.busy_until = 0.0
                soon, late = Fake("soon", make()), Fake("late")
                m = self.model({"soon": soon, "late": late})
                self.assertEqual(await _collect(m), ["bedrock0", "bedrock1"])
                self.assertEqual(claude_credits.DEAD, {})
                self.assertEqual(late.calls, 0)  # 混雑は次のクレジットへは回さない
                await _collect(m)
                self.assertEqual(soon.calls, 1)  # 待つ間は Bedrock
                fallback._State.busy_until = 0.0
                soon.error = None
                self.assertEqual(await _collect(m), ["soon0", "soon1"])

    async def test_failure_after_output_is_not_rerouted(self):
        m = self.model({"soon": Fake("soon", OVERLOADED(), after=1), "late": Fake("late")})
        with self.assertRaises(anthropic.InternalServerError):
            await _collect(m)
        self.assertEqual(m.fallback.calls, 0)

    async def test_context_overflow_goes_to_summarizer(self):
        m = self.model({"soon": Fake("soon", ContextWindowOverflowException("too long")), "late": Fake("late")})
        with self.assertRaises(ContextWindowOverflowException):
            await _collect(m)
        self.assertEqual(m.fallback.calls, 0)

    async def test_missing_credentials_skips_to_the_next_credit(self):
        def creds(c):
            if c["name"] == "soon":
                raise RuntimeError("no rule")
            return c["name"]
        with mock.patch.object(fallback, "credentials", side_effect=creds):
            m = self.model({"late": Fake("late")})
            self.assertEqual(await _collect(m), ["late0", "late1"])
        self.assertIn(TWO[0]["key"], claude_credits.DEAD)

    async def test_switched_off_never_calls_api(self):
        fallback._State.disabled_reason = "switched_off"
        soon = Fake("soon")
        self.assertEqual(await _collect(self.model({"soon": soon})), ["bedrock0", "bedrock1"])
        self.assertEqual(soon.calls, 0)


class Ledger(_Base, unittest.IsolatedAsyncioTestCase):
    credits = TWO[:1]

    async def test_refused_api_call_costs_zero_and_bedrock_is_counted(self):
        async def refused(self, *args, **kwargs):
            raise CREDIT()
            yield  # noqa

        async def bedrock(self, *args, **kwargs):
            yield {"metadata": {"usage": {"inputTokens": 1000, "outputTokens": 100}}}

        ledger = usage.Ledger()
        token = usage.CURRENT.set(ledger)
        try:
            with mock.patch.object(usage.AnthropicModel, "stream", refused), \
                    mock.patch.object(usage.BedrockModel, "stream", bedrock):
                api = usage.MeteredAnthropicModel(client_args={"api_key": "k"}, model_id="claude-sonnet-5-5", max_tokens=10)
                bed = usage.MeteredModel(model_id="global.anthropic.claude-sonnet-5-5")
                _ = [e async for e in fallback.FallbackModel(lambda creds: api, bed).stream([])]
        finally:
            usage.CURRENT.reset(token)
        result = ledger.snapshot(0)
        self.assertTrue(result["complete"])
        self.assertEqual([c["model"] for c in result["calls"]], ["claude-sonnet-5-5", "global.anthropic.claude-sonnet-5-5"])
        self.assertAlmostEqual(result["usd"], (1000 * 2 + 100 * 10) / 1_000_000)


class AuxAsk(_Base, unittest.TestCase):
    """話題の判定・要約の1往復（ask_text）も Claude API を期限の近いクレジットから使う。"""

    def _client(self, name, result=None, error=None):
        client = mock.Mock()
        if error:
            client.messages.create.side_effect = error
        else:
            client.messages.create.return_value = result
        fallback._Aux.clients[next(c["key"] for c in TWO if c["name"] == name)] = client
        return client

    @staticmethod
    def _msg():
        from types import SimpleNamespace as NS
        return NS(content=[NS(type="text", text='{"decision": "same"}')],
                  usage=NS(input_tokens=1000, output_tokens=100, cache_read_input_tokens=None,
                           cache_creation_input_tokens=0))

    def test_answers_with_claude_api_and_returns_bedrock_shaped_usage(self):
        client = self._client("soon", self._msg())
        text, tokens = fallback.ask_text("claude-haiku-5-5", "sys", "q", 2000, "low")
        self.assertEqual(text, '{"decision": "same"}')
        self.assertEqual(tokens, {"inputTokens": 1000, "outputTokens": 100,
                                  "cacheReadInputTokens": 0, "cacheWriteInputTokens": 0})
        kwargs = client.messages.create.call_args.kwargs
        self.assertEqual(kwargs["model"], "claude-haiku-5-5")
        self.assertEqual(kwargs["output_config"], {"effort": "low"})

    def test_out_of_credit_moves_to_the_next_credit(self):
        self._client("soon", error=CREDIT())
        late = self._client("late", self._msg())
        self.assertEqual(fallback.ask_text("claude-haiku-5-5", "sys", "q", 2000, "low")[0], '{"decision": "same"}')
        late.messages.create.assert_called_once()
        self.assertIn(TWO[0]["key"], claude_credits.DEAD)

    def test_all_credits_gone_returns_none(self):
        self._client("soon", error=CREDIT())
        self._client("late", error=BILLING())
        self.assertIsNone(fallback.ask_text("claude-haiku-5-5", "sys", "q", 2000, "low"))

    def test_busy_only_pauses_the_aux_side(self):
        self._client("soon", error=OVERLOADED())
        self.assertIsNone(fallback.ask_text("claude-haiku-5-5", "sys", "q", 2000, "low"))
        self.assertEqual(claude_credits.DEAD, {})
        self.assertEqual(fallback._State.busy_until, 0.0)
        self.assertGreater(fallback._Aux.busy_until, 0.0)

    def test_switched_off_skips_claude_api(self):
        fallback._State.disabled_reason = "switched_off"
        client = self._client("soon")
        self.assertIsNone(fallback.ask_text("claude-haiku-5-5", "sys", "q", 2000, "low"))
        client.messages.create.assert_not_called()

    def test_topics_records_claude_api_haiku_cost(self):
        import topics
        ledger = usage.Ledger()
        token = usage.CURRENT.set(ledger)
        try:
            with mock.patch.object(fallback, "ask_text", return_value=("ok", {"inputTokens": 1000, "outputTokens": 100})), \
                 mock.patch.object(topics._bedrock, "converse") as converse:
                self.assertEqual(topics._ask(topics.NEXT, "q", 300, "suggest"), "ok")
                converse.assert_not_called()
        finally:
            usage.CURRENT.reset(token)
        result = ledger.snapshot(0)
        self.assertEqual(result["calls"][0]["model"], "claude-haiku-5-5")
        self.assertAlmostEqual(result["usd"], .00015)


class WarmUp(_Base, unittest.TestCase):
    def test_counts_tokens_once_to_fetch_the_pass_before_the_first_question(self):
        client = mock.Mock()
        fallback._Aux.clients[TWO[0]["key"]] = client
        fallback.warm_up("claude-haiku-5-5")
        client.messages.count_tokens.assert_called_once()

    def test_switched_off_does_nothing(self):
        fallback._State.disabled_reason = "switched_off"
        with mock.patch.object(fallback.anthropic, "Anthropic") as make:
            fallback.warm_up("claude-haiku-5-5")
            make.assert_not_called()


class SharedCredential(unittest.TestCase):
    def test_answer_and_aux_share_one_credential_per_credit(self):
        with mock.patch.dict(fallback._CREDS, clear=True), \
             mock.patch.object(fallback.anthropic, "WorkloadIdentityCredentials", side_effect=lambda **k: object()):
            self.assertIs(fallback.credentials(TWO[0]), fallback.credentials(TWO[0]))
            self.assertIsNot(fallback.credentials(TWO[0]), fallback.credentials(TWO[1]))


class Copies(unittest.TestCase):
    def test_claude_credits_is_identical_in_every_deploy_unit(self):
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[2]
        main = (root / "agent/claude_credits.py").read_text()
        for rel in ("slides/claude_credits.py", "video/claude_credits.py", "infra/lambda/turn-flag/claude_credits.py"):
            with self.subTest(rel=rel):
                self.assertEqual((root / rel).read_text(), main)


if __name__ == "__main__":
    unittest.main()
