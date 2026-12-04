"""監視画面の「現在のクレジット」（infra/lambda/usage-page/credits_view.py）の検査"""
import datetime
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/lambda/usage-page"))
import credits_view as cv  # noqa: E402

cv.LEDGER_TABLE = "ledger"  # 尽きた印の台帳（検査では偽物の Ddb が答える）

JST = cv.JST
NOW = datetime.datetime(2026, 12, 2, 4, 0, tzinfo=JST)
CREDITS = [
    {"name": "personal-credit", "label": "Personal", "amount": 100, "expires": "2026-12-03T09:00:00+09:00"},
    {"name": "team-credit", "label": "Team", "amount": 120, "expires": "2026-12-15T09:00:00+09:00"},
]
OFF_AT = datetime.datetime(2026, 11, 29, 4, 0, tzinfo=JST)


class Ddb:
    def __init__(self, offs):
        self.offs = offs

    def scan(self, **_kw):
        return {"Items": [{"pk": {"S": f"credit#off#{k}"}, "at": {"N": str(t.timestamp())}} for k, t in self.offs.items()]}


class Billing:
    def get_credits(self, **kw):
        assert kw["payerAccountFlag"] is True
        def c(desc, amount, rem, end, account="111"):
            return {"creditType": "Promotion", "accountId": account, "description": desc, "endDate": end,
                    "initialAmount": {"currencyAmount": str(amount)}, "remainingAmount": {"currencyAmount": str(rem)},
                    "estimatedAmount": {"currencyAmount": str(rem)}}
        return {"credits": [
            c("AWS Heroes 2026 Additional Credit Benefit", 3000, 2891.79, "2028-10-01T09:00:00+09:00"),
            c("JAWS-UG Community AWS Samurai 2024 - 2025", 2000, 1608.49, "2027-01-01T09:00:00+09:00"),
            c("AWSHeroes-2025-PromotionalCredit-1000", 1000, 0, "2027-01-01T09:00:00+09:00"),
            c("all products", 1000, 871, "2026-01-01T09:00:00+09:00"),  # 期限切れ
            c("Free Trial Promotion", 35, 35, "2027-01-01T09:00:00+09:00", account="222"),  # 他のアカウントの試用
        ]}


class ClaudeTests(unittest.TestCase):
    def test_active_credit_counts_from_previous_used_up(self):
        calls = []
        def api_usd(start, end):
            calls.append((start, end))
            return 60.0
        rows = cv.compute_claude(NOW, api_usd, Ddb({"personal-credit#2026-12-03T09:00:00+09:00": OFF_AT}),
                                 credits=cv.claude_credits({"CLAUDE_CREDITS": json.dumps(CREDITS)}))
        self.assertEqual([r["status"] for r in rows], ["used_up", "active"])
        self.assertEqual(calls, [(OFF_AT, NOW)])
        self.assertAlmostEqual(rows[1]["remaining"], 60.0)
        self.assertAlmostEqual(rows[1]["per_day"], 20.0)
        self.assertTrue(rows[1]["runs_out"].startswith("2026-12-05T"))

    def test_since_overrides_previous_mark(self):
        start = datetime.datetime(2026, 11, 30, 4, 0, tzinfo=JST)
        items = [dict(CREDITS[1], since=start.isoformat()), dict(CREDITS[0], expires="2026-12-31T02:25:00+09:00")]
        calls = []
        rows = cv.compute_claude(NOW, lambda s, e: calls.append(s) or 20.0, Ddb({}),
                                 credits=cv.claude_credits({"CLAUDE_CREDITS": json.dumps(items)}))
        self.assertEqual([r["name"] for r in rows], ["Team", "Personal"])
        self.assertEqual([r["status"] for r in rows], ["active", "waiting"])
        self.assertEqual(calls, [start])
        self.assertAlmostEqual(rows[0]["remaining"], 100.0)

    def test_first_credit_without_mark_has_unknown_balance(self):
        rows = cv.compute_claude(NOW, lambda s, e: 1 / 0, Ddb({}),
                                 credits=cv.claude_credits({"CLAUDE_CREDITS": json.dumps(CREDITS)}))
        self.assertEqual([r["status"] for r in rows], ["active", "waiting"])
        self.assertIsNone(rows[0]["remaining"])

    def test_old_mark_for_previous_expiry_is_ignored(self):
        rows = cv.compute_claude(NOW, lambda s, e: 0.0, Ddb({"personal-credit#2026-11-03": OFF_AT}),
                                 credits=cv.claude_credits({"CLAUDE_CREDITS": json.dumps(CREDITS)}))
        self.assertEqual(rows[0]["status"], "active")


class AwsTests(unittest.TestCase):
    def test_lists_live_credits_in_expiry_order(self):
        old = cv.AWS_PAYER
        cv.AWS_PAYER = "111"
        try:
            out = cv.compute_aws(NOW, Billing())
        finally:
            cv.AWS_PAYER = old
        self.assertEqual([c["name"] for c in out["credits"]], ["JAWS-UG Samurai", "AWS Heroes 2026 追加"])
        self.assertEqual(out["credits"][0]["expires"], "2026-12-31")
        self.assertEqual([c["status"] for c in out["credits"]], ["active", "waiting"])
        self.assertEqual([c["claude"] for c in out["credits"]], [False, True])
        self.assertEqual(out["used_up"], 1)


class RenderTests(unittest.TestCase):
    def test_render_shows_each_credit_and_survives_missing_aws(self):
        data = {"at": NOW.isoformat(), "aws": None, "claude": [
            {"name": "Team", "amount": 120, "status": "active", "remaining": 56.0,
             "expires": "2026-12-15T09:00:00+09:00", "runs_out": "2026-12-04T20:00:00+09:00"}]}
        page = cv.render(data)
        self.assertIn("残り 約$56 / $120", page)
        self.assertIn("12/4（金）ごろ尽きる見込み", page)
        self.assertIn("取得できませんでした", page)
        self.assertEqual(cv.render(None), "")


if __name__ == "__main__":
    unittest.main()
