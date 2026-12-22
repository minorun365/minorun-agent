import datetime
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "knowledge/tools"))
import community_events as ce  # noqa: E402

JST = datetime.timezone(datetime.timedelta(hours=9))
AT = datetime.datetime(2026, 12, 16, 6, 0, tzinfo=JST)

AREA = [{"name": "東京支部", "url": "https://jawsug.connpass.com/"},
        {"name": "青森支部", "url": "https://jaws-tohoku.connpass.com/"},
        {"name": "仙台支部", "url": "https://jaws-tohoku.connpass.com/"},
        {"name": "大阪支部", "url": "https://jawsugosaka.connpass.com/"}]
LIST = [{"name": "関西IoT", "url": "https://jawsugosaka.doorkeeper.jp/"},
        {"name": "AI/ML支部", "url": "https://jawsug-ai.connpass.com/"}]


def entry(title, when, place="オンライン", num=1):
    summary = f"開催日時: {when}&lt;br /&gt;開催場所: {place}&lt;br /&gt;&lt;br /&gt;&lt;h1&gt;本文&lt;/h1&gt;"
    return (f"<entry><title>{title}</title><link href=\"https://x.connpass.com/event/{num}/?utm_source=feed&amp;a=1\" rel=\"alternate\"/>"
            f"<summary type=\"html\">{summary}</summary></entry>")


def feed(*entries):
    return ("<?xml version=\"1.0\" encoding=\"utf-8\"?><feed xmlns=\"http://www.w3.org/2005/Atom\"><title>t</title>"
            + "".join(entries) + "</feed>").encode()


class FakeFetch:
    def __init__(self, feeds):
        self.feeds, self.calls = feeds, []

    def __call__(self, url):
        self.calls.append(url)
        if "sheetName=area" in url:
            return 200, json.dumps(AREA).encode()
        if "sheetName=list" in url:
            return 200, json.dumps(LIST).encode()
        sub = url.split("//")[1].split(".")[0]
        return self.feeds.get(sub, (404, b""))


class ParseTests(unittest.TestCase):
    def test_same_day(self):
        self.assertEqual(ce.parse_when("開催日時: 2027/01/14 12:00 ～ 13:00"),
                         ("2027-01-14T12:00:00+09:00", "2027-01-14T13:00:00+09:00"))

    def test_multi_day_with_end_date(self):
        self.assertEqual(ce.parse_when("開催日時: 2027/02/13 12:00 ～ 2027/02/14 15:00"),
                         ("2027-02-13T12:00:00+09:00", "2027-02-14T15:00:00+09:00"))

    def test_overnight_without_end_date(self):
        self.assertEqual(ce.parse_when("開催日時: 2026/12/31 23:00 ～ 01:00"),
                         ("2026-12-31T23:00:00+09:00", "2027-01-01T01:00:00+09:00"))

    def test_unreadable(self):
        self.assertIsNone(ce.parse_when("開催日時: 未定"))
        self.assertIsNone(ce.parse_when("開催日時: 2027/02/30 12:00 ～ 13:00"))

    def test_feed_entries_and_place(self):
        events = ce.parse_feed(feed(entry("A", "2027/01/14 12:00 ～ 13:00"),
                                    entry("B", "2027/01/15 19:00 ～ 21:00", place="東京都港区", num=2),
                                    entry("日時なし", "未定", num=3)), "東京支部")
        self.assertEqual([e["title"] for e in events], ["A", "B"])
        self.assertTrue(events[0]["online"])
        self.assertFalse(events[1]["online"])
        self.assertEqual(events[1]["place"], "東京都港区")
        self.assertEqual(events[0]["url"], "https://x.connpass.com/event/1/")

    def test_broken_feed_raises(self):
        with self.assertRaises(ValueError):
            ce.parse_feed(b"<html>Forbidden", "x")
        with self.assertRaises(ValueError):
            ce.parse_feed(b"<?xml version='1.0'?><rss></rss>", "x")


class CollectTests(unittest.TestCase):
    def collect(self, feeds, previous=None):
        fetch = FakeFetch(feeds)
        data = ce.collect(fetch=fetch, sleep=lambda s: None, at=AT, previous=previous or {})
        return data, fetch

    def test_groups_shared_feed_fetched_once_and_non_connpass_marked(self):
        data, fetch = self.collect({
            "jawsug": (200, feed(entry("東京の回", "2027/01/14 12:00 ～ 13:00"))),
            "jaws-tohoku": (200, feed(entry("東北の回", "2027/01/20 19:00 ～ 21:00", num=2))),
            "jawsugosaka": (200, feed()), "jawsug-ai": (200, feed())})
        self.assertEqual(sum("jaws-tohoku" in u for u in fetch.calls), 1)
        self.assertEqual(len(data["groups"]), 6)
        tohoku = next(e for e in data["events"] if e["title"] == "東北の回")
        self.assertEqual(tohoku["group"], "青森支部・仙台支部")
        iot = next(g for g in data["groups"] if g["name"] == "関西IoT")
        self.assertEqual(iot["schedule"], "日程は未取得")
        ai = next(g for g in data["groups"] if g["name"] == "AI/ML支部")
        self.assertIn("AI", ai["keywords"])
        self.assertEqual(next(g for g in data["groups"] if g["name"] == "大阪支部")["region"], "関西")
        self.assertEqual([p for p in ce.check(data, AT) if not p.startswith("支部が")], [])

    def test_ended_events_dropped_and_duplicates_merged(self):
        data, _ = self.collect({
            "jawsug": (200, feed(entry("終わった回", "2026/12/10 19:00 ～ 21:00"),
                                 entry("次の回", "2027/01/14 12:00 ～ 13:00", num=2))),
            "jawsug-ai": (200, feed(entry("次の回（別の支部の一覧にも載る）", "2027/01/14 12:00 ～ 13:00", num=2)))})
        self.assertEqual([e["title"] for e in data["events"]], ["次の回"])

    def test_failed_group_keeps_previous_future_events(self):
        previous = {"groups": [], "events": [
            {"title": "前回の大阪の回", "group": "大阪支部", "starts_at": "2027-01-10T14:00:00+09:00",
             "ends_at": "2027-01-10T17:00:00+09:00", "place": "大阪府", "online": False, "url": "https://o/1"},
            {"title": "前回の終わった回", "group": "大阪支部", "starts_at": "2026-12-01T14:00:00+09:00",
             "ends_at": "2026-12-01T17:00:00+09:00", "place": "大阪府", "online": False, "url": "https://o/2"}]}
        data, _ = self.collect({"jawsug": (200, feed()), "jaws-tohoku": (200, feed()), "jawsug-ai": (200, feed()),
                                "jawsugosaka": (500, b"")}, previous)
        self.assertEqual([e["title"] for e in data["events"]], ["前回の大阪の回"])
        self.assertTrue(data["events"][0]["stale"])
        osaka = next(g for g in data["groups"] if g["name"] == "大阪支部")
        self.assertEqual((osaka["status"], osaka["schedule"]), ("failed", "前回取得した日程"))
        self.assertEqual(data["fetch"]["failed"], ["jawsugosaka"])

    def test_broken_feed_is_one_failure(self):
        data, _ = self.collect({"jawsug": (200, b"<html>"), "jaws-tohoku": (200, feed()),
                                "jawsugosaka": (200, feed()), "jawsug-ai": (200, feed())})
        self.assertEqual(data["fetch"]["failed"], ["jawsug"])
        self.assertEqual(data["fetch"]["ok"], 3)

    def test_429_stops_the_rest_and_refused_is_not_retried_within_a_week(self):
        data, fetch = self.collect({"jawsug": (429, b"")})
        feeds_called = [u for u in fetch.calls if "ja.atom" in u]
        self.assertEqual(len(feeds_called), 1)
        self.assertEqual(data["fetch"]["refused"], ["jawsug"])
        self.assertEqual(sorted(data["fetch"]["skipped"]), ["jaws-tohoku", "jawsug-ai", "jawsugosaka"])
        # 次の日の回：東京は取りに行かない
        next_day = FakeFetch({"jaws-tohoku": (200, feed()), "jawsugosaka": (200, feed()), "jawsug-ai": (200, feed())})
        ce.collect(fetch=next_day, sleep=lambda s: None, at=AT + datetime.timedelta(days=1), previous=data)
        self.assertFalse(any("//jawsug.connpass" in u for u in next_day.calls))
        later = FakeFetch({})
        ce.collect(fetch=later, sleep=lambda s: None, at=AT + datetime.timedelta(days=8), previous=data)
        self.assertTrue(any("//jawsug.connpass" in u for u in later.calls))

    def test_official_list_down_uses_previous_groups(self):
        first, _ = self.collect({"jawsug": (200, feed())})
        down = lambda url: (503, b"") if "script.google" in url else (200, feed())  # noqa: E731
        data = ce.collect(fetch=down, sleep=lambda s: None, at=AT, previous=first)
        self.assertEqual(data["source"]["groups_from"], "previous")
        self.assertEqual(len(data["groups"]), 6)
        with self.assertRaises(RuntimeError):
            ce.collect(fetch=down, sleep=lambda s: None, at=AT, previous={})


class CheckAndPublishTests(unittest.TestCase):
    def test_mostly_failed_is_not_published(self):
        data = {"groups": [{"name": f"支部{i}"} for i in range(60)], "events": [],
                "fetch": {"attempted": 10, "ok": 3}}
        problems = ce.check(data, AT)
        self.assertTrue(any("3/10" in p for p in problems))
        with self.assertRaises(SystemExit):
            ce.publish(data)   # 検査で止まり、S3 へはつながない

    def test_check_finds_bad_rows(self):
        e = {"title": "t", "group": "g", "starts_at": "2027-01-14T13:00:00+09:00", "ends_at": "2027-01-14T12:00:00+09:00",
             "url": "https://a/1"}
        utc = {**e, "starts_at": "2027-01-14T03:00:00+00:00", "ends_at": "2027-01-14T04:00:00+00:00", "url": "https://a/2"}
        data = {"groups": [{"name": "a"}], "events": [e, e, utc], "fetch": {"attempted": 1, "ok": 1}}
        problems = "\n".join(ce.check(data, AT))
        for word in ("支部が 1 件", "重複", "終わりが始まりより前", "日本時間ではありません"):
            self.assertIn(word, problems)


if __name__ == "__main__":
    unittest.main()
