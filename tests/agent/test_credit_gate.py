import json
import unittest
from unittest import mock

import claude_credits
import credit

C = claude_credits.load({"CLAUDE_CREDITS": json.dumps([
    {"name": "second", "org": "o", "rule": "r", "svac": "s", "expires": "2099-12-15T09:00:00+09:00"}])})[0]


class Ledger(unittest.TestCase):
    def setUp(self):
        self.ddb = mock.Mock()
        patches = [mock.patch.object(credit, "QUOTA_TABLE", "t"), mock.patch.dict(credit._SEEN, clear=True),
                   mock.patch.object(credit, "_client", return_value=self.ddb)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_off_flag_is_per_credit_and_grant(self):
        self.ddb.get_item.return_value = {"Item": {"pk": {"S": "x"}}}
        self.assertTrue(credit.is_off(C))
        key = self.ddb.get_item.call_args.kwargs["Key"]["pk"]["S"]
        self.assertEqual(key, "credit#off#second#2099-12-15T09:00:00+09:00")

    def test_reads_the_ledger_once_per_five_minutes(self):
        self.ddb.get_item.return_value = {}
        self.assertFalse(credit.is_off(C))
        self.assertFalse(credit.is_off(C))
        self.ddb.get_item.assert_called_once()

    def test_unreadable_ledger_does_not_stop_claude_api(self):
        self.ddb.get_item.side_effect = RuntimeError("boom")
        self.assertFalse(credit.is_off(C))

    def test_switch_off_writes_the_flag_and_remembers_it(self):
        credit.switch_off(C, "answers:BadRequestError")
        item = self.ddb.put_item.call_args.kwargs["Item"]
        self.assertEqual(item["pk"]["S"], "credit#off#second#2099-12-15T09:00:00+09:00")
        self.assertTrue(credit.is_off(C))
        self.ddb.get_item.assert_not_called()

    def test_no_table_means_never_off(self):
        with mock.patch.object(credit, "QUOTA_TABLE", ""):
            self.assertFalse(credit.is_off(C))
            credit.switch_off(C, "x")
        self.ddb.put_item.assert_not_called()


if __name__ == "__main__":
    unittest.main()
