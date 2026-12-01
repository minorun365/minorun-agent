"""1回の質問で複数のスライドを頼む（2026-12-02 みのるん決定）：1本ずつ受け付け、同じURLの二度目と安全弁の本数を超えた分だけ断る。
受け付けた分には一覧で見分ける名前と、今日あと何本作れるかを付ける。画面へはURLを送らない。"""
import json
import unittest
from unittest.mock import MagicMock, patch

import app
import slides
import tools


def make(**kw):
    return getattr(tools.make_slides, "_tool_func", tools.make_slides)(**kw)


class MultiTurnTests(unittest.TestCase):
    def setUp(self):
        self.turn = tools.Turn()
        self.turn.user = "u1"
        tools.Turn.current = self.turn
        self.addCleanup(setattr, tools.Turn, "current", None)
        self.n = 0
        def fake_start(material, *a, **k):
            self.n += 1
            return {"status": "accepted", "job": f"job{self.n:05d}xyz", "label": slides.label_of(material), "remaining": 5 - self.n, "note": "ok"}
        p = patch.object(slides, "start", side_effect=fake_start); p.start(); self.addCleanup(p.stop)

    def test_three_urls_are_three_jobs(self):
        for u in ("https://a.example/1", "https://b.example/2", "https://c.example/3"):
            self.assertEqual(make(url=u)["status"], "accepted")
        self.assertEqual([d["label"] for d in self.turn.slides], ["a.example の記事", "b.example の記事", "c.example の記事"])
        self.assertEqual(self.turn.slides[-1]["remaining"], 2)

    def test_same_url_twice_is_not_made_twice(self):
        make(url="https://a.example/1")
        r = make(url="https://a.example/1")
        self.assertEqual(r["status"], "duplicate")
        self.assertEqual(len(self.turn.slides), 1)

    def test_safety_cap_per_question(self):
        for i in range(slides.MAX_PER_TURN):
            make(url=f"https://a.example/{i}")
        self.assertEqual(make(url="https://a.example/x")["status"], "too_many")
        self.assertEqual(len(self.turn.slides), slides.MAX_PER_TURN)

    def test_job_is_hidden_from_model_and_url_from_screen(self):
        r = make(url="https://a.example/1")
        self.assertNotIn("job", r)
        sent = app._public(self.turn.slides[0])
        self.assertNotIn("_url", sent)
        self.assertEqual(sent["base"], "/s/job00001xyz/")


class SkippedTests(unittest.TestCase):
    def test_counts_refused_after_some_accepted(self):
        turn = tools.Turn(); turn.user = "u1"; tools.Turn.current = turn
        self.addCleanup(setattr, tools.Turn, "current", None)
        answers = iter([{"status": "accepted", "job": "jobaaaaaaaa1", "label": "a"}, {"status": "limit", "note": "x"}, {"status": "limit", "note": "x"}])
        with patch.object(slides, "start", side_effect=lambda *a, **k: next(answers)):
            for u in ("https://a.example/1", "https://a.example/2", "https://a.example/3"):
                make(url=u)
        self.assertEqual((len(turn.slides), turn.slides_skipped, turn.slides_skip_reason), (1, 2, "limit"))

    def test_first_refusal_is_not_skipped(self):
        # 1本も受け付けていないときは、従来どおり本文（上限の案内）を画面に出すので数えない
        turn = tools.Turn(); turn.user = "u1"; tools.Turn.current = turn
        self.addCleanup(setattr, tools.Turn, "current", None)
        with patch.object(slides, "start", return_value={"status": "limit", "note": "x"}):
            make(url="https://a.example/1")
        self.assertEqual(turn.slides_skipped, 0)


class Canceled(Exception):
    def __init__(self, codes):
        super().__init__("canceled")
        self.response = {"CancellationReasons": [{"Code": c} for c in codes]}


class ConflictTests(unittest.TestCase):
    """同時に呼ばれた受付が同じ行へ書いてぶつかったら、やり直す（2026-12-02 本番で3本目が落ちた）"""
    def ddb(self, effects):
        ddb = MagicMock()
        ddb.exceptions.TransactionCanceledException = Canceled
        ddb.transact_write_items.side_effect = effects
        return ddb

    def count(self, ddb):
        with patch.object(slides, "_clients", {"dynamodb": ddb}), patch.object(slides, "_sleep", lambda s: None):
            return slides._count("tb", [("guest#a#d", 2), ("all#d", 200)])

    def test_retries_conflict_then_succeeds(self):
        ddb = self.ddb([Canceled(["TransactionConflict", "None"]), Canceled(["None", "TransactionConflict"]), None])
        self.assertIsNone(self.count(ddb))
        self.assertEqual(ddb.transact_write_items.call_count, 3)

    def test_limit_after_conflict_is_reported(self):
        ddb = self.ddb([Canceled(["TransactionConflict", "None"]), Canceled(["ConditionalCheckFailed", "None"])])
        self.assertEqual(self.count(ddb), 0)

    def test_gives_up_after_retries(self):
        ddb = self.ddb([Canceled(["TransactionConflict", "None"])] * (slides.CONFLICT_RETRIES + 1))
        with self.assertRaises(Canceled):
            self.count(ddb)


class ToolErrorTests(unittest.TestCase):
    def test_exception_becomes_error_status_and_is_shown(self):
        turn = tools.Turn(); turn.user = "u1"; tools.Turn.current = turn
        self.addCleanup(setattr, tools.Turn, "current", None)
        answers = iter([{"status": "accepted", "job": "jobaaaaaaaa1", "label": "a"}, RuntimeError("conflict")])
        def fake(*a, **k):
            r = next(answers)
            if isinstance(r, Exception):
                raise r
            return r
        with patch.object(slides, "start", side_effect=fake):
            make(url="https://a.example/1")
            r = make(url="https://a.example/2")
        self.assertEqual(r["status"], "error")
        self.assertEqual((turn.slides_skipped, turn.slides_skip_reason), (1, "error"))


class LabelAndRemainingTests(unittest.TestCase):
    def test_label(self):
        self.assertEqual(slides.label_of("https://www.qiita.com/x"), "qiita.com の記事")
        self.assertEqual(slides.label_of({"kind": "topic", "topic": "Strands Agents の新機能"}), "Strands Agents の新機能")

    def remaining(self, n, **kw):
        ddb = MagicMock()
        ddb.get_item.return_value = {"Item": {"n": {"N": str(n)}}} if n is not None else {}
        with patch.object(slides, "_clients", {"dynamodb": ddb}):
            return slides.remaining("tb", kw.get("user", "u1"), kw.get("anon", ""), user_daily=5, guest_daily=2,
                                    unlimited=kw.get("unlimited", False)), ddb

    def test_remaining_for_user_and_guest(self):
        self.assertEqual(self.remaining(3)[0], 2)
        self.assertEqual(self.remaining(None)[0], 5)
        left, ddb = self.remaining(1, user="", anon="a1")
        self.assertEqual(left, 1)
        self.assertTrue(ddb.get_item.call_args.kwargs["Key"]["pk"]["S"].startswith("guest#a1#"))

    def test_unlimited_has_no_remaining(self):
        self.assertIsNone(self.remaining(3, unlimited=True)[0])

    def test_start_returns_label_and_remaining_and_writes_label(self):
        ddb = MagicMock(); s3 = MagicMock()
        ddb.get_item.return_value = {"Item": {"n": {"N": "1"}}}
        with patch.object(slides, "_clients", {"dynamodb": ddb, "s3": s3, "bedrock-agentcore": MagicMock()}), \
             patch.object(slides, "_spawn", lambda fn, *a: None):
            r = slides.start("https://zenn.dev/x", "", "u1", runtime="arn", table="tb", bucket="bk", user_daily=5, total_daily=200)
        self.assertEqual((r["label"], r["remaining"]), ("zenn.dev の記事", 4))
        self.assertEqual(json.loads(s3.put_object.call_args.kwargs["Body"])["label"], "zenn.dev の記事")


if __name__ == "__main__":
    unittest.main()
