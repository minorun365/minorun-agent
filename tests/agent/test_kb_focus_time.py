"""時刻を聞く問いでは、長いチャンクから時刻の書かれた行を残す（agent/tools.py の _focus）。npm run test:agent で走る。

12/1 の本番で「EXPOって何時からいつまでやってるん？」と聞かれ、ナレッジの検索でいちばん上に出た
4,329字のチャンクから、1,968字目の開場時間の行が落ちて「公式で確認できない」と答えた。
fixture_expo_chunk.json はそのときと同じ問いでナレッジベースが返した本物のチャンク。
"""

import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "agent"))

import tools  # noqa: E402

CHUNK = json.loads((HERE / "fixture_expo_chunk.json").read_text())
HOURS = "火・水曜が10:00〜18:00"


class TimeQuestionKeepsClockLines(unittest.TestCase):
    def test_hours_line_is_beyond_the_old_cut(self):
        self.assertIn(HOURS, CHUNK["text"])
        self.assertNotIn(HOURS, CHUNK["text"][:tools.KB_TEXT_LIMIT])

    def test_casual_time_questions_keep_hours(self):
        for q in (CHUNK["query"], "エキスポ何時まで開いとる？", "expoいつまでやっとるん", "What time does the Expo open?"):
            with self.subTest(q=q):
                out = tools._focus(CHUNK["text"], q)
                self.assertIn(HOURS, out)
                self.assertLessEqual(len(out), tools.KB_TEXT_LIMIT)


if __name__ == "__main__":
    unittest.main()
