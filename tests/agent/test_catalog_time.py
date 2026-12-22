"""セッション検索の時刻の絞り込み（「水曜の昼食後」など）。npm run test:agent で走る。"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import catalog  # noqa: E402


def _session(code, slots, title="Agents"):
    return {"code": code, "title": title, "abstract": "", "type": "Breakout session",
            "times": [{"date": d, "start": s, "end": "", "room": room, "utc_start": f"{d.replace('-', '/')} {s}:00"}
                      for d, s, room in slots]}


SNAP = {"retrieved": "2026-10-26T00:00:00+09:00", "sessions": {s["code"]: s for s in [
    _session("AM1", [("2026-12-02", "08:30", "Venetian")]),
    _session("PM1", [("2026-12-02", "13:30", "Venetian")]),
    _session("PM2", [("2026-12-02", "16:00", "MGM Grand")]),
    # 水曜は午前、木曜は午後。日付と時刻は同じ回でそろわないと当たらない
    _session("MIX", [("2026-12-02", "09:00", "Wynn"), ("2026-12-03", "14:00", "Wynn")]),
    # 再演は末尾に -R・-R1 が付く
    _session("ACT9-R", [("2026-11-30", "08:00", "Caesars Forum")], title="Galaxy"),
    _session("ACT9-R1", [("2026-12-01", "10:30", "Caesars Forum")], title="Galaxy"),
]}}


class TimeFilter(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(catalog, "snapshot", return_value=SNAP)
        patcher.start()
        self.addCleanup(patcher.stop)

    def codes(self, **kw):
        return [s["code"] for s in catalog.search(**kw)[2]]

    def test_code_without_repeat_suffix_returns_all_repeats(self):
        self.assertEqual(self.codes(query="ACT9"), ["ACT9-R", "ACT9-R1"])
        self.assertEqual(self.codes(query="ACT9-R1"), ["ACT9-R1"])

    def test_after_lunch_without_keyword_returns_afternoon_only(self):
        self.assertEqual(self.codes(day="2026-12-02", start_after="13:00"), ["PM1", "PM2"])

    def test_before_noon(self):
        self.assertEqual(self.codes(day="2026-12-02", start_before="12:00"), ["AM1", "MIX"])

    def test_day_and_time_must_match_the_same_slot(self):
        self.assertNotIn("MIX", self.codes(day="2026-12-02", start_after="13:00"))
        self.assertEqual(self.codes(day="2026-12-03", start_after="13:00"), ["MIX"])

    def test_loose_time_format(self):
        self.assertEqual(self.codes(day="2026-12-02", start_after="13", start_before="15:00"), ["PM1"])

    def test_unreadable_time_is_ignored(self):
        self.assertEqual(len(self.codes(day="2026-12-02", start_after="昼食後")), 4)


if __name__ == "__main__":
    unittest.main()


class TypeSummary(unittest.TestCase):
    """返す8件が朝食やグッズ配布で埋まっても、ほかの形式の回が当たっていることを件数で返す"""

    def test_by_type_counts_all_hits_not_only_returned(self):
        def item(code, kind, start):
            return {"code": code, "title": code, "abstract": "", "type": kind,
                    "times": [{"date": "2026-11-30", "start": start, "end": "", "room": "Venetian",
                               "utc_start": f"2026/11/30 {start}:00"}]}
        meals = [item(f"SVC{i}", "Event service", "07:00") for i in range(8)]
        snap = {"retrieved": "2026-11-30T23:00:00+09:00", "sessions": {s["code"]: s for s in meals + [
            item("WS1", "Workshop", "08:30"), item("WS2", "Workshop", "08:00")]}}
        with mock.patch.object(catalog, "snapshot", return_value=snap):
            _, total, hits, by_type = catalog.search(day="2026-11-30", start_before="10:00")
        self.assertEqual(total, 10)
        # 語なしのときは形式ごとに2件までを先に取るので、朝食8件の後ろのワークショップも名前つきで返る
        self.assertEqual([h["code"] for h in hits][:4], ["SVC0", "SVC1", "WS2", "WS1"])
        self.assertEqual(by_type["Workshop"], {"count": 2, "first_start": "2026-11-30 08:00"})
        self.assertEqual(by_type["Event service"]["count"], 8)


class SameTimeWithoutQuery(unittest.TestCase):
    """語と時刻を両方入れたときは、語を外した同じ時間帯の全体も返す（朝イチの取りこぼし）"""

    def test_keyword_and_time_also_returns_whole_window(self):
        import tools

        def item(code, kind, start, title):
            return {"code": code, "title": title, "abstract": "", "type": kind,
                    "times": [{"date": "2026-11-30", "start": start, "end": "", "room": "Venetian",
                               "utc_start": f"2026/11/30 {start}:00"}]}
        snap = {"retrieved": "2026-11-30T23:00:00+09:00", "sessions": {s["code"]: s for s in [
            item("AMZ1", "Workshop", "08:30", "Keynote notes agent"), item("WS2", "Workshop", "08:00", "Agents")]}}
        fn = getattr(tools.search_sessions, "_tool_func", None) or tools.search_sessions.__wrapped__
        with mock.patch.object(catalog, "snapshot", return_value=snap), \
                mock.patch.object(catalog, "start_verify", return_value=None):
            out = fn(query="keynote", day="2026-11-30", start_before="10:00")
            plain = fn(query="", day="2026-11-30", start_before="10:00")
        self.assertEqual(out["matched"], 1)
        self.assertEqual(out["same_time_without_query"]["by_type"]["Workshop"],
                         {"count": 2, "first_start": "2026-11-30 08:00"})
        self.assertNotIn("same_time_without_query", plain)


class FullAbstractForTopHits(unittest.TestCase):
    """先頭の回は概要を全文で渡す。実務の案内は説明文の末尾にあり、240字で切ると届かない（12/1 5Kの受付）"""

    def test_top_hits_get_whole_abstract(self):
        import tools

        long = "Get ready for a 5K. " * 20 + "Official bibs and sign up will be at Allegiant Stadium."
        snap = {"retrieved": "2026-12-01T16:00:00+09:00", "sessions": {s["code"]: s for s in [
            {"code": f"ACT05{n}", "title": "5K Run", "abstract": long, "type": "Featured experience",
             "times": [{"date": "2026-12-02", "start": f"0{6 + n}:30", "end": "", "room": "Allegiant Stadium",
                        "utc_start": f"2026/12/02 1{4 + n}:30:00"}]} for n in range(3)]}}
        fn = getattr(tools.search_sessions, "_tool_func", None) or tools.search_sessions.__wrapped__
        with mock.patch.object(catalog, "snapshot", return_value=snap), \
                mock.patch.object(catalog, "start_verify", return_value=None):
            out = fn(query="5K")
        abstracts = [s["abstract"] for s in out["sessions"]]
        self.assertEqual(len(abstracts), 3)
        self.assertTrue(all(a.endswith("Allegiant Stadium.") for a in abstracts[:tools.FULL_ABSTRACTS]))
        self.assertEqual(len(abstracts[-1]), 240)
