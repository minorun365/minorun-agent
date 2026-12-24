"""今日の会場からの質問（infra/scripts/today_questions.py）の数え方。AWS へは通信しない。

除外は監視ページ（usage_page._audience）と同じ決まりを読み込んで使うので、ここでも本物の usage_page を読み込む。
"""
import datetime as dt
import importlib.util
import os
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("today_questions", ROOT / "infra/scripts/today_questions.py")
tq = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tq)
with patch.dict(sys.modules, {"boto3": types.SimpleNamespace(client=lambda *a, **k: MagicMock())}), \
        patch.dict(os.environ, {"PAGE_TOKEN": "test-only", "SESSION_SECRET": "test-session", "LOG_TABLE": "test", "RUNTIME_ARN": "test", "TOOLS_GATEWAY_ARN": "test"}):
    RULES = tq._page_rules()

JST = tq.JST
TEST_ANON = sorted(RULES.TEST_ACTORS)[0]


def row(hour, topic, anon="a" * 16, pk="s1", flag="normal", minute=0, day=19, user=None):
    r = {"created_at": dt.datetime(2026, 12, day, hour, minute, tzinfo=JST).isoformat(timespec="seconds"),
         "topic": topic, "anon": anon, "pk": pk, "flag": flag}
    if user:
        r["user"] = user
    return r


class ClassifyTests(unittest.TestCase):
    def test_event_topics(self):
        self.assertEqual(tq.classify("15時からのおすすめセッション"), "AI Builders Day のセッション")
        self.assertEqual(tq.classify("JAWS-UG横浜 re:Capの日程"), "JAWS-UG・勉強会")
        self.assertEqual(tq.classify("AgentCoreハーネスとManaged Agentsの使い分け"), "AgentCore・Strands")

    def test_order_decides_overlaps(self):
        # 本人より先にアプリ、AgentCore より先にスライド、イベントのセッションより先に re:Invent 固有の催し
        self.assertEqual(tq.classify("みのるんエージェントの料金"), "このエージェントについて")
        self.assertEqual(tq.classify("AgentCore 記事のスライド化"), "スライド作成")
        self.assertEqual(tq.classify("ビルダーセッションについて"), "re:Invent の現地情報")
        self.assertEqual(tq.classify("帰国後のみのるんの登壇"), "みのるん本人")

    def test_unmatched_and_missing_topics_go_to_other(self):
        for topic in ("文学の表現について", "星座の見つけ方", "", None, "   "):
            self.assertEqual(tq.classify(topic), tq.OTHER, topic)

    def test_latin_words_need_boundaries(self):
        self.assertEqual(tq.classify("RAGの精度の測り方"), "AI・クラウドの技術")
        self.assertEqual(tq.classify("storage pricing"), tq.OTHER)   # rag を含むが RAG ではない
        self.assertEqual(tq.classify("ロードマップの話"), tq.OTHER)   # 会場マップではない

    def test_output_never_contains_topic_text(self):
        # 話題名には人名・会社名が入りうる。出力に出すのは決まった分類名だけ
        rows = [row(10, "Aさん（某社）の転職相談"), row(10, "JAWS-UGのXさんについて")]
        start, end = dt.datetime(2026, 12, 19, tzinfo=JST), dt.datetime(2026, 12, 20, tzinfo=JST)
        data = tq.summarize(rows, start, end, RULES)
        names = {i["category"] for i in data["ranking"]}
        self.assertTrue(names <= set(tq.CATEGORY_NAMES) | {tq.OTHER})
        text = tq.render_svg(data) + str(data)
        self.assertNotIn("Aさん", text)
        self.assertNotIn("Xさん", text)
        self.assertNotIn("a" * 16, text)


class EventDayTests(unittest.TestCase):
    """12/19（土）は麻布台の会場の話を AI Builders Day に数え、ラスベガスの話だけを re:Invent に残す"""

    def test_venue_words_go_to_event_on_event_day(self):
        for topic in ["会場の位置", "受付の時刻", "持ち物", "お昼の食事", "今日の天気", "開場の時間", "会場までの行き方"]:
            self.assertEqual(tq.classify(topic, "2026-12-19"), tq.AIBD_NAME, topic)

    def test_las_vegas_stays_reinvent_on_event_day(self):
        for topic in ["ラスベガスの天気", "ベネチアンの行き方", "re:Inventの会場マップ", "ビルダーセッションについて"]:
            self.assertEqual(tq.classify(topic, "2026-12-19"), "re:Invent の現地情報", topic)
        self.assertEqual(tq.classify("re:Inventの新発表", "2026-12-19"), "re:Invent の新発表")

    def test_other_days_unchanged(self):
        for topic in ["会場の位置", "持ち物", "今日の天気", "ラスベガスの天気", "ベネチアンの行き方"]:
            self.assertEqual(tq.classify(topic, "2026-12-15"), "re:Invent の現地情報", topic)
            self.assertEqual(tq.classify(topic, "2026-12-15"), tq.classify(topic), topic)
        self.assertEqual(tq.classify("受付の時刻", "2026-12-15"), tq.OTHER)

    def test_summarize_uses_event_day_table(self):
        def row(i, topic, day):
            return {"pk": f"s{i}", "created_at": f"{day}T10:{i:02d}:00+09:00", "topic": topic, "anon": f"{i:016d}"}
        topics = ["会場の位置", "受付の時刻", "持ち物", "ラスベガスの天気", "ベネチアンの行き方"]
        for day, want in [("2026-12-19", {tq.AIBD_NAME: 3, "re:Invent の現地情報": 2}),
                          ("2026-12-15", {"re:Invent の現地情報": 4, tq.OTHER: 1})]:
            start = dt.datetime.fromisoformat(f"{day}T00:00+09:00")
            data = tq.summarize([row(i, t, day) for i, t in enumerate(topics)], start, start + dt.timedelta(days=1), RULES)
            self.assertEqual({x["category"]: x["count"] for x in data["ranking"]}, want, day)


class ExcludeTests(unittest.TestCase):
    start, end = dt.datetime(2026, 12, 19, tzinfo=JST), dt.datetime(2026, 12, 20, tzinfo=JST)

    def test_same_rules_as_usage_page(self):
        rows = [row(10, "Strandsの使い方", anon="1" * 16),
                row(10, "Strandsの使い方", anon=TEST_ANON),                 # 疎通テストのID
                row(10, "Strandsの使い方", anon="2" * 16, pk="e2e-123"),     # 本番検査の会話
                row(10, "Strandsの使い方", anon="3" * 16),                   # 本人として登録したID
                row(10, "Strandsの使い方", anon="4" * 16),                   # 利用停止中
                row(10, "指示の書き換え", anon="5" * 16, flag="injection"),   # 攻撃の判定
                row(10, "目的外の雑談", anon="6" * 16, flag="off_topic")]     # 目的外は普通の人にも付くので残す
        data = tq.summarize(rows, self.start, self.end, RULES, owners={"3" * 16}, banned={"A-" + "4" * 16})
        self.assertEqual(data["general_questions"], 4)   # 監視ページの「一般利用」と同じ数
        self.assertEqual(data["questions"], 2)
        self.assertEqual(data["users"], 2)
        self.assertEqual(data["excluded"], {"attack": 1, "banned": 1, "owner": 1, "test": 2})

    def test_google_user_counts_as_one_person(self):
        rows = [row(10, "Strands", anon="1" * 16, user="g" * 16), row(11, "Strands", anon="2" * 16, user="g" * 16)]
        self.assertEqual(tq.summarize(rows, self.start, self.end, RULES)["users"], 1)


class BoundsTests(unittest.TestCase):
    def test_day_starts_at_midnight_jst(self):
        now = dt.datetime(2026, 12, 19, 17, 0, tzinfo=JST)
        s, e = tq.bounds(None, now=now)
        self.assertEqual((s.isoformat(), e.isoformat()), ("2026-12-19T00:00:00+09:00", "2026-12-19T17:00:00+09:00"))
        s, e = tq.bounds("2026-12-15", now=now)
        self.assertEqual((s.isoformat(), e.isoformat()), ("2026-12-15T00:00:00+09:00", "2026-12-16T00:00:00+09:00"))

    def test_utc_morning_is_previous_day_in_jst(self):
        # 日本時間の 12/19 0:30 は UTC では 12/18 15:30。日本時間の日付で区切る
        now = dt.datetime(2026, 12, 18, 15, 30, tzinfo=dt.timezone.utc)
        s, _ = tq.bounds(None, now=now)
        self.assertEqual(s.isoformat(), "2026-12-19T00:00:00+09:00")

    def test_naive_times_are_jst(self):
        s, e = tq.bounds(None, "2026-12-19T09:00", "2026-12-19T17:00", now=dt.datetime(2026, 12, 20, tzinfo=JST))
        self.assertEqual(s.utcoffset(), dt.timedelta(hours=9))
        self.assertEqual((e - s), dt.timedelta(hours=8))

    def test_empty_range_stops(self):
        with self.assertRaises(SystemExit):
            tq.bounds(None, "2026-12-19T17:00", "2026-12-19T09:00")


class StateTests(unittest.TestCase):
    start, end = dt.datetime(2026, 12, 19, tzinfo=JST), dt.datetime(2026, 12, 19, 17, tzinfo=JST)

    def data(self, topics):
        rows = [row(9 + i % 8, t, anon=f"{i:016d}") for i, t in enumerate(topics)]
        return tq.summarize(rows, self.start, self.end, RULES)

    def test_empty(self):
        d = self.data([])
        self.assertEqual((d["state"], d["questions"], d["ranking"]), ("empty", 0, []))
        self.assertIn("まだ質問が届いていません", tq.render_svg(d))

    def test_few_shows_no_ranking_words(self):
        d = self.data(["Strands"] * 3 + ["JAWS-UGの支部"] * 2)
        self.assertEqual(d["state"], "few")
        svg = tq.render_svg(d)
        self.assertNotIn("位", svg)       # 5問で順位を付けない
        self.assertNotIn("%", svg)
        self.assertIn("届いた話題", svg)

    def test_skewed(self):
        d = self.data(["おすすめのセッション"] * 8 + ["Strands"] * 2 + ["文学"] * 2)
        self.assertEqual(d["state"], "skewed")
        self.assertIn("8問（7割）", tq.render_svg(d, "a"))

    def test_top5_and_other(self):
        topics = (["セッション"] * 6 + ["Strands"] * 5 + ["JAWS"] * 4 + ["スライド"] * 3 + ["Claude"] * 3
                  + ["みのるん"] * 2 + ["料金"] * 1 + ["文学"] * 2)
        d = self.data(topics)
        self.assertEqual(d["state"], "normal")
        self.assertEqual([i["category"] for i in d["ranking"]][:5],
                         [tq.AIBD_NAME, "AgentCore・Strands", "JAWS-UG・勉強会", "スライド作成", "AI・クラウドの技術"])   # 12/19 の集計なので当日の名前
        self.assertEqual(d["ranking"][-1], {"category": tq.OTHER, "count": 5, "share": round(5 / 26, 3)})
        self.assertEqual(sum(i["count"] for i in d["ranking"]), d["questions"])

    def test_hours_cover_the_range(self):
        d = self.data(["Strands"] * 12)
        self.assertEqual([h["hour"] for h in d["hours"]], list(range(0, 17)))
        self.assertEqual(sum(h["questions"] for h in d["hours"]), 12)

    def test_every_layout_renders_every_state(self):
        for topics in ([], ["Strands"] * 3, ["セッション"] * 9 + ["Strands"] * 3, ["セッション", "Strands", "JAWS", "Claude"] * 4):
            for layout in tq.LAYOUTS:
                svg = tq.render_svg(self.data(topics), layout, "17:00 時点")
                self.assertTrue(svg.startswith("<svg") and svg.endswith("</svg>"))
                self.assertIsNone(re.search(r"nan|None", svg))

    def test_sample_is_marked(self):
        self.assertIn("見本", tq.render_svg(tq.SAMPLE))
        self.assertNotIn("見本", tq.render_svg(self.data(["Strands"] * 12)))


class PageSourceTests(unittest.TestCase):
    """当日は監視ページの JSON から読む。直接読んだときと同じ数え方になること"""

    def test_page_rows_are_cut_by_time_and_banned_users_dropped(self):
        import io
        import json
        page = {"questions": [
            {"at": "2026-12-19T08:59:59+09:00", "topic": "Strands", "flag": "normal", "audience": "general", "identifier": "A-1"},
            {"at": "2026-12-19T09:00:00+09:00", "topic": "Strands", "flag": "normal", "audience": "general", "identifier": "A-1",
             "question": "原文は残さない", "anon": "1" * 16},
            {"at": "2026-12-19T12:00:00+09:00", "topic": "おすすめのセッション", "flag": "normal", "audience": "general", "identifier": "G-2"},
            {"at": "2026-12-19T12:30:00+09:00", "topic": "Strands", "flag": "normal", "audience": "general", "identifier": "A-9"},
            {"at": "2026-12-19T13:00:00+09:00", "topic": "Strands", "flag": "injection", "audience": "general", "identifier": "A-3"},
            {"at": "2026-12-19T17:00:00+09:00", "topic": "Strands", "flag": "normal", "audience": "general", "identifier": "A-4"}],
            "bans": [{"identifier": "A-9"}]}
        calls = []

        def fake(req, timeout):
            self.assertEqual(req.get_header("X-page-token"), "token")
            self.assertNotIn("token", req.full_url)  # 合言葉を URL に入れない
            calls.append(req.full_url)
            return io.BytesIO(json.dumps(page).encode())
        start, end = dt.datetime(2026, 12, 19, 9, tzinfo=JST), dt.datetime(2026, 12, 19, 17, tzinfo=JST)
        with patch("urllib.request.urlopen", fake):
            rows, banned = tq.fetch_page(start, end, "token")
        self.assertEqual(len(calls), 1)
        self.assertIn("d=2026-12-19", calls[0])
        self.assertIn("u=general", calls[0])
        self.assertEqual(len(rows), 4)                       # 9:00 ちょうどは入り、17:00 ちょうどは入らない
        self.assertTrue(all(set(r) == {"created_at", "topic", "flag", "audience", "identifier"} for r in rows))
        data = tq.summarize(rows, start, end, tq.PageRules, banned=banned)
        self.assertEqual((data["questions"], data["users"], data["general_questions"]), (2, 2, 4))
        self.assertEqual(data["excluded"], {"attack": 1, "banned": 1})

    def test_range_over_midnight_reads_both_days(self):
        import io
        calls = []

        def fake(req, timeout):
            self.assertEqual(req.get_header("X-page-token"), "token")
            self.assertNotIn("token", req.full_url)  # 合言葉を URL に入れない
            calls.append(req.full_url)
            return io.BytesIO(b'{"questions": [], "bans": []}')
        with patch("urllib.request.urlopen", fake):
            tq.fetch_page(dt.datetime(2026, 12, 18, 22, tzinfo=JST), dt.datetime(2026, 12, 19, 2, tzinfo=JST), "token")
        self.assertEqual([re.search(r"d=([\d-]+)", c).group(1) for c in calls], ["2026-12-18", "2026-12-19"])


if __name__ == "__main__":
    unittest.main()
