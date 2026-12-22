import datetime
import json
import unittest
from unittest.mock import MagicMock, patch

import community_events as ce

JST = datetime.timezone(datetime.timedelta(hours=9))
NOW = datetime.datetime(2026, 12, 19, 12, 0, tzinfo=JST)   # AI Builders Day（土）の昼


def ev(title, group, start, end, place="オンライン", online=None, url=None):
    return {"title": title, "group": group, "starts_at": start, "ends_at": end, "place": place,
            "online": ("オンライン" in place) if online is None else online,
            "url": url or f"https://example.connpass.com/event/{abs(hash(title)) % 10**6}/"}


GROUPS = [
    {"name": "東京支部", "area": "東京", "region": "関東", "theme": "", "url": "https://jawsug.connpass.com/", "keywords": []},
    {"name": "京都支部", "area": "京都", "region": "関西", "theme": "", "url": "https://jawsug-kyoto.connpass.com/", "keywords": []},
    {"name": "大阪支部", "area": "大阪", "region": "関西", "theme": "", "url": "https://jawsugosaka.connpass.com/", "keywords": []},
    {"name": "AI/ML支部", "area": "", "region": "", "theme": "AI/ML支部", "url": "https://jawsug-ai.connpass.com/",
     "keywords": ["AI", "生成AI", "機械学習"]},
    {"name": "初心者支部", "area": "", "region": "", "theme": "初心者支部", "url": "https://jawsug-bgnr.connpass.com/",
     "keywords": ["初心者", "入門"]},
]
EVENTS = [
    ev("終わった回", "東京支部", "2026-12-18T19:00:00+09:00", "2026-12-18T21:00:00+09:00"),
    ev("いま開催中の回", "初心者支部", "2026-12-19T10:00:00+09:00", "2026-12-19T13:00:00+09:00"),
    ev("日をまたぐ合宿", "AI/ML支部", "2026-12-19T09:00:00+09:00", "2026-12-20T15:00:00+09:00",
       place="東京都港区麻布台1-3-1", online=False),
    ev("京都の回", "京都支部", "2027-01-14T19:00:00+09:00", "2027-01-14T21:00:00+09:00",
       place="京都府京都市下京区", online=False),
    ev("大阪の生成AI勉強会", "大阪支部", "2027-01-10T14:00:00+09:00", "2027-01-10T17:00:00+09:00",
       place="大阪府大阪市北区", online=False),
    ev("ずっと先の回", "東京支部", "2027-06-01T19:00:00+09:00", "2027-06-01T21:00:00+09:00"),
]
DATA = {"as_of": "2026-12-19T06:00:00+09:00", "groups": GROUPS, "events": EVENTS}


class SearchTests(unittest.TestCase):
    def search(self, data=DATA, **kw):
        with patch.object(ce, "_load", return_value=data), \
                patch.object(ce.datetime, "datetime", wraps=datetime.datetime) as clock:
            clock.now.return_value = NOW
            return ce.search_community_events(**kw)

    def titles(self, result):
        return [e["title"] for e in result["events"]]

    def test_ended_events_are_not_returned_and_ongoing_ones_are(self):
        titles = self.titles(self.search())
        self.assertNotIn("終わった回", titles)
        self.assertIn("いま開催中の回", titles)
        self.assertIn("日をまたぐ合宿", titles)

    def test_sorted_by_start_and_far_future_cut_by_days(self):
        result = self.search()
        self.assertEqual(self.titles(result), ["日をまたぐ合宿", "いま開催中の回", "大阪の生成AI勉強会", "京都の回"])
        self.assertIn("ずっと先の回", self.titles(self.search(days=180)))

    def test_jst_label_has_machine_weekday(self):
        result = self.search(query="AI")
        camp = next(e for e in result["events"] if e["title"] == "日をまたぐ合宿")
        self.assertEqual(camp["starts_at"], "2026-12-19（土） 09:00")
        self.assertEqual(camp["ends_at"], "2026-12-20（日） 15:00")
        # UTC で渡されても日本時間で返す
        self.assertEqual(ce.jst_label(datetime.datetime(2027, 1, 14, 3, 0, tzinfo=datetime.timezone.utc)), "2027-01-14（木） 12:00")

    def test_interest_filter_uses_group_keywords_and_title(self):
        titles = self.titles(self.search(query="生成AI"))
        self.assertEqual(set(titles), {"日をまたぐ合宿", "大阪の生成AI勉強会"})
        self.assertEqual(self.titles(self.search(query="初心者")), ["いま開催中の回"])

    def test_kyoto_does_not_match_tokyo_address(self):
        result = self.search(area="京都")
        self.assertEqual(self.titles(result), ["京都の回"])
        self.assertEqual([g["name"] for g in result["groups"]], ["京都支部"])

    def test_region_and_online(self):
        self.assertEqual(set(self.titles(self.search(area="関西"))), {"京都の回", "大阪の生成AI勉強会"})
        self.assertEqual(self.titles(self.search(area="オンライン")), ["いま開催中の回"])
        self.assertEqual(self.titles(self.search(area="東京都")), ["日をまたぐ合宿"])

    def test_no_match_gives_area_groups_and_note(self):
        result = self.search(query="サーバーレス", area="東京")
        self.assertEqual(result["events"], [])
        self.assertEqual([g["name"] for g in result["groups"]], ["東京支部"])
        self.assertIn("日程を作らない", result["note"])

    def test_limits(self):
        many = {"as_of": "x", "groups": GROUPS * 3,
                "events": [ev(f"回{i}", "東京支部", f"2026-12-{20 + i}T19:00:00+09:00", f"2026-12-{20 + i}T21:00:00+09:00")
                           for i in range(10)]}
        result = self.search(data=many)
        self.assertEqual(len(result["events"]), 8)
        self.assertLessEqual(len(result["groups"]), 5)

    def test_broken_rows_are_skipped(self):
        data = {"as_of": "x", "groups": GROUPS + ["壊れた行"],
                "events": EVENTS + [{"title": "日時なし"}, "壊れた行", ev("日時の崩れ", "東京支部", "2026/13/40", "?")]}
        titles = self.titles(self.search(data=data))
        self.assertNotIn("日時なし", titles)
        self.assertNotIn("日時の崩れ", titles)

    def test_missing_data_returns_empty_with_note(self):
        result = self.search(data=None)
        self.assertEqual(result["events"], [])
        self.assertEqual(result["groups"], [])
        self.assertIn("jaws-ug.jp/act", result["note"])


class LoadTests(unittest.TestCase):
    def setUp(self):
        ce._cache.update(at=0.0, data=None)

    def tearDown(self):
        ce._cache.update(at=0.0, data=None)

    def client(self, body=None, error=None):
        s3 = MagicMock()
        if error:
            s3.get_object.side_effect = error
        else:
            s3.get_object.return_value = {"Body": MagicMock(read=MagicMock(return_value=body))}
        return s3

    def test_missing_file_is_none(self):
        with patch.object(ce.boto3, "client", return_value=self.client(error=Exception("AccessDenied"))):
            self.assertIsNone(ce._load())

    def test_broken_json_is_none(self):
        with patch.object(ce.boto3, "client", return_value=self.client(b"{broken")):
            self.assertIsNone(ce._load())
        ce._cache.update(at=0.0)
        with patch.object(ce.boto3, "client", return_value=self.client(b'{"events": "x"}')):
            self.assertIsNone(ce._load())

    def test_cached_for_a_minute(self):
        s3 = self.client(json.dumps(DATA).encode())
        with patch.object(ce.boto3, "client", return_value=s3):
            self.assertEqual(ce._load()["as_of"], DATA["as_of"])
            ce._load()
        self.assertEqual(s3.get_object.call_count, 1)
        self.assertEqual(s3.get_object.call_args.kwargs["Key"], "announcements/jawsug-events.json")


if __name__ == "__main__":
    unittest.main()
