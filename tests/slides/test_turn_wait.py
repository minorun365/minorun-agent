"""同時に作る本数の枠（2026-12-02）：1人3本まで。前に頼んだ分が終わるまで順番を待ち、落ちた分では枠が埋まったままにならない。

実行：cd slides && SLIDES_BUCKET=x uv run -q --with-requirements requirements.txt python -m unittest discover -s ../tests/slides -t ../tests/slides
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
import turn_wait  # noqa: E402

NOW = 1_800_000_000


def jobs(*names, at=NOW - 60):
    return [{"job": n, "at": at} for n in names]


class EarlierTests(unittest.TestCase):
    def test_only_jobs_requested_before_me(self):
        self.assertEqual(turn_wait.earlier_jobs(jobs("a", "b", "me", "c"), "me", NOW), ["a", "b"])

    def test_not_in_list_does_not_wait(self):
        self.assertEqual(turn_wait.earlier_jobs(jobs("a", "b"), "me", NOW), [])

    def test_old_jobs_are_not_counted(self):
        old = [{"job": "old", "at": NOW - turn_wait.WORKING - 1}]
        self.assertEqual(turn_wait.earlier_jobs(old + jobs("me"), "me", NOW), [])

    def test_busy_ignores_finished_and_unreadable(self):
        stage = {"a": "writing", "b": "done", "c": "error", "d": None, "e": "queued"}.get
        self.assertEqual(turn_wait.busy_count(["a", "b", "c", "d", "e"], stage), 2)


class WaitTests(unittest.TestCase):
    def run_wait(self, listed, stages, event=None):
        clock = {"t": float(NOW)}
        told = []
        def sleep(s):
            clock["t"] += s
        with mock.patch.object(turn_wait, "_jobs", side_effect=lambda t, o: listed(clock["t"])):
            waited = turn_wait.wait_for_slot(event or {"job": "me", "user": "u1"}, "tb", lambda j: stages(j, clock["t"]),
                                             told.append, sleep=sleep, clock=lambda: clock["t"])
        return waited, told

    def test_starts_at_once_with_two_running(self):
        waited, told = self.run_wait(lambda t: jobs("a", "b", "me"), lambda j, t: "writing")
        self.assertEqual((waited, told), (0, []))

    def test_fourth_waits_until_one_finishes(self):
        # a は 60秒後に終わる。それまで「順番待ち」を1回だけ書く
        stage = lambda j, t: "done" if j == "a" and t >= NOW + 60 else "writing"
        waited, told = self.run_wait(lambda t: jobs("a", "b", "c", "me"), stage)
        self.assertEqual(told, [3])
        self.assertEqual(waited, 60)

    def test_gives_up_waiting_after_max(self):
        waited, told = self.run_wait(lambda t: jobs("a", "b", "c", "me"), lambda j, t: "writing")
        self.assertGreaterEqual(waited, turn_wait.MAX_WAIT)
        self.assertEqual(told, [3])

    def test_list_error_does_not_block(self):
        with mock.patch.object(turn_wait, "_jobs", side_effect=RuntimeError("down")):
            self.assertEqual(turn_wait.wait_for_slot({"job": "me", "user": "u1"}, "tb", lambda j: "writing", lambda b: None), 0)

    def test_no_owner_does_not_wait(self):
        self.assertEqual(turn_wait.wait_for_slot({"job": "me"}, "tb", lambda j: "writing", lambda b: None), 0)


if __name__ == "__main__":
    unittest.main()
