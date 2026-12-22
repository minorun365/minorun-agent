"""AI Builders Day 2026（12/19）の時間割の道具（agent/event_guide.py）のテスト。AWS は呼ばない。npm run test:agent で走る。"""

import datetime
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import app  # noqa: E402
import event_guide  # noqa: E402
import prompt  # noqa: E402
import research  # noqa: E402
import tighten  # noqa: E402
import tools  # noqa: E402
from event_schedule import validate  # noqa: E402

DATA = json.loads(event_guide.BUNDLED.read_text())


def guide(*args):
    with mock.patch.object(event_guide, "load", return_value=DATA):
        return event_guide.guide(*args)


def ids(result):
    return {t: [s["id"] for s in rows] for t, rows in result["tracks"].items()}


class Data(unittest.TestCase):
    def test_bundled_copy_is_valid(self):
        self.assertEqual(validate(DATA), [])
        self.assertEqual(len(DATA["sessions"]), 27)

    def test_overlap_in_a_track_is_rejected(self):
        broken = json.loads(json.dumps(DATA))
        broken["sessions"][0]["end"] = "14:10"  # A-1340 が A-1405 に食い込む
        broken["sessions"][0]["minutes"] = 30
        self.assertTrue(any("重なる" in e for e in validate(broken)))

    def test_prep_has_source_and_is_short(self):
        preps = [p for s in DATA["sessions"] for p in s.get("prep", [])]
        self.assertGreaterEqual(len(preps), 10)
        for p in preps:
            self.assertTrue(p["url"].startswith("https://"), p["term"])
            self.assertLessEqual(len(p["note"]), 130, p["term"])
        # ナレッジと公式で確かめられなかった語は、告知ページの説明として印を付ける
        self.assertEqual([p["term"] for p in preps if p.get("unverified")], ["Strands Robots"])


class Plan(unittest.TestCase):
    def test_whole_day_lists_every_slot_once(self):
        self.assertEqual(guide()["plan_slots"], ["13:40", "14:05", "14:30", "15:00", "15:35", "16:00", "16:40", "17:05", "17:30"])
        self.assertNotIn("plan_slots", guide("15:00"))

    def test_ids_do_not_reach_the_model(self):
        for args in ((), ("15:00",), ("", "MCP")):
            self.assertNotIn('"id"', json.dumps(event_guide._without_ids(guide(*args)), ensure_ascii=False))


class Slots(unittest.TestCase):
    def test_three_tracks_at_15(self):
        r = guide("15:00")
        self.assertEqual(ids(r), {"A": ["A-1500"], "B": ["B-1500"], "C": ["C-1500", "C-1520"]})
        self.assertNotIn("no_session_tracks", r)

    def test_japanese_time_words(self):
        self.assertEqual(guide("15時から")["time"], "15:00")
        self.assertEqual(guide("17時半")["time"], "17:30")
        self.assertEqual(guide("3時")["time"], "15:00")

    def test_track_b_has_no_session_at_16(self):
        r = guide("16:00", "", "B")
        self.assertEqual(r["no_session_tracks"], ["B"])
        self.assertEqual(ids(r), {"A": ["A-1600"], "B": [], "C": ["C-1600"]})

    def test_last_slot(self):
        self.assertEqual(ids(guide("17:30")), {"A": ["A-1730"], "B": ["B-1730"], "C": ["C-1730"]})

    def test_keynote_time_moves_to_next_slot_and_keeps_keynote(self):
        r = guide("13:00")
        self.assertEqual(r["time"], "13:40")
        self.assertTrue(r["program"][0]["title"].startswith("キーノート"))

    def test_after_last_session(self):
        self.assertEqual(guide("19:00")["tracks"], {})

    def test_track_filter(self):
        self.assertEqual(ids(guide("17:30", "", "C")), {"C": ["C-1730"]})


class Search(unittest.TestCase):
    def test_phrase_ranks_first(self):
        self.assertEqual([s["id"] for s in guide("", "AgentCore Memory")["matches"]], ["C-1600"])

    def test_mcp_auth(self):
        got = [s["id"] for s in guide("", "MCP 認証")["matches"]]
        self.assertIn("B-1500", got)
        self.assertIn("A-1500", got)

    def test_query_with_time(self):
        self.assertEqual([s["id"] for s in guide("15:00", "OAuth")["matches"]], ["B-1500"])

    def test_no_args_returns_whole_day_short(self):
        r = guide()
        self.assertEqual(len(r["sessions"]), 27)
        self.assertIn("access", r["venue"])
        self.assertTrue(all(len(s["abstract"]) <= 71 for s in r["sessions"]))


class Loading(unittest.TestCase):
    def setUp(self):
        event_guide._cache.update(at=0.0, data=None)

    def tearDown(self):
        event_guide._cache.update(at=0.0, data=None)

    def test_broken_s3_falls_back_to_bundled(self):
        with mock.patch.object(event_guide, "KNOWLEDGE_BUCKET", "b"), \
                mock.patch.object(event_guide.boto3, "client") as client:
            client.return_value.get_object.return_value = {"Body": mock.Mock(read=lambda: b"{broken")}
            self.assertEqual(len(event_guide.load()["sessions"]), 27)

    def test_s3_version_wins(self):
        newer = json.loads(json.dumps(DATA))
        newer["sessions"][0]["title"] = "差し替えた題"
        with mock.patch.object(event_guide, "KNOWLEDGE_BUCKET", "b"), \
                mock.patch.object(event_guide.boto3, "client") as client:
            client.return_value.get_object.return_value = {"Body": mock.Mock(read=lambda: json.dumps(newer).encode())}
            self.assertEqual(event_guide.load()["sessions"][0]["title"], "差し替えた題")

    def test_nothing_means_no_info(self):
        with mock.patch.object(event_guide, "KNOWLEDGE_BUCKET", ""), \
                mock.patch.object(event_guide, "BUNDLED", Path("/nonexistent.json")):
            self.assertEqual(event_guide.guide()["status"], "none")


class Wiring(unittest.TestCase):
    def test_tool_is_registered_everywhere(self):
        names = [getattr(t, "tool_name", "") for t in tools.ALL]
        self.assertIn("get_event_sessions", names)
        self.assertIn("get_event_sessions", app.LABELS)
        self.assertIn("get_event_sessions", app.LABELS_EN)
        self.assertIn("get_event_sessions", research.SEARCH_TOOLS)
        poses = (Path(__file__).resolve().parents[2] / "web/src/poses.ts").read_text()
        self.assertIn("get_event_sessions:", poses)

    def test_event_instructions_expire_after_the_day(self):
        jst = datetime.timezone(datetime.timedelta(hours=9))
        on_day = datetime.datetime(2026, 12, 19, 17, 0, tzinfo=jst)
        after = datetime.datetime(2026, 12, 20, 0, 1, tzinfo=jst)
        with mock.patch.object(prompt.pack, "value", side_effect=lambda k, d: d):
            self.assertTrue(any("AI Builders Day" in t for t in prompt.promos(on_day)))
            self.assertFalse(any("AI Builders Day" in t for t in prompt.promos(after)))

    def test_day_plan_is_not_tightened(self):
        long = "13:40 B REST API の MCP 化\n" * 12
        with mock.patch.object(tighten.topics, "_ask") as ask:
            self.assertIsNone(tighten.tighten("MCPの認証で困ってる。1日の予定を組んで", long))
            ask.assert_not_called()

    def test_date_is_written_without_today_or_tomorrow(self):
        # 日本の 12/19 をラスベガスの 12/18 と比べて「明日12/19」と答えたため、開催日は日付だけで渡す（2026-12-16）
        for today, status in ((datetime.date(2026, 12, 18), "upcoming"), (datetime.date(2026, 12, 19), "today"), (datetime.date(2026, 12, 20), "finished")):
            with mock.patch.object(event_guide, "_today", return_value=today):
                out = guide("15:00")
                self.assertEqual(out["when"], "12/19（土）")
                self.assertEqual(out["status"], status)
                self.assertNotRegex(out["when"] + out["note"].split("「今日」「明日」とは書きません")[1], "今日|明日")

    def test_answers_from_the_timetable_are_not_tightened(self):
        # 3トラックを見比べた答えを削ると、トラックCの回が落ちた（実モデルで確認、2026-12-16）
        turn = tools.Turn()
        turn.tools_used.append("get_event_sessions")
        long = "トラックA 15:00〜 MCP Server でスライド作成（Aさん）\n" * 8
        with mock.patch.object(tools.Turn, "current", turn), mock.patch.object(tighten.topics, "_ask") as ask:
            self.assertIsNone(app._shorten(None, "15時からのおすすめは？", long, False))
            ask.assert_not_called()


if __name__ == "__main__":
    unittest.main()
