"""毎問の質問にいまの日時を添える（日付を言わない問いでも今日の曜日で答える。12/4）。"""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "agent"))

import tools  # noqa: E402


class ClockTest(unittest.TestCase):
    def test_thursday_in_las_vegas(self):
        jst = datetime.datetime(2026, 12, 4, 0, 7, tzinfo=tools.JST)
        c = tools.clock(jst)
        self.assertTrue(c["las_vegas"].startswith("2026-12-03（木） 07:07"))
        self.assertTrue(c["japan"].startswith("2026-12-04（金） 00:07"))
        self.assertEqual(c["conference"], "会期 4 日目")


class ClockLineTest(unittest.TestCase):
    def test_ergo_conversation_says_so(self):
        import app
        self.assertNotIn("Ergo", app._clock_line())
        self.assertIn("Amazon Ergo", app._clock_line(ergo=True))


if __name__ == "__main__":
    unittest.main()
