"""回答の出典リンクを、モデルが見た URL と照らし合わせて直す（agent/link_check.py）。npm run test:agent で走る。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import link_check  # noqa: E402

PROMPT = ("Mac なら「文字起こしちゃん」（ https://github.com/minorun365/live-dictation ）、"
          "iPhone なら https://github.com/minorun365/handy-translator 。")
TOOL = [{"toolResult": {"content": [{"text": '{"url": "https://speakerdeck.com/nokomoro3/re-invent-ni-iku-mae-ni-shi-te-okitai-genchi-sanka-no-nouhau", '
                                             '"u2": "https://registration.awsevents.com/flow/awsevents/reinvent2026/eventcatalog/page/eventcatalog?search=ACT053", '
                                             '"u3": "https://registration.awsevents.com/flow/awsevents/reinvent2026/eventcatalog/page/eventcatalog?search=ACT012-R"}'}]}}]


class FixLinks(unittest.TestCase):
    def setUp(self):
        self.seen = link_check.known_urls(PROMPT, TOOL)

    def test_dropped_owner_is_restored(self):
        text = "Mac なら「文字起こしちゃん」（[GitHub](https://github.com/live-dictation)）が使えます。"
        out, fixed, unverified = link_check.fix(text, self.seen)
        self.assertIn("(https://github.com/minorun365/live-dictation)", out)
        self.assertEqual(fixed, [{"from": "https://github.com/live-dictation", "to": "https://github.com/minorun365/live-dictation"}])
        self.assertEqual(unverified, [])

    def test_seen_links_are_untouched(self):
        text = ("[GitHub](https://github.com/minorun365/handy-translator) "
                "[公式](https://registration.awsevents.com/flow/awsevents/reinvent2026/eventcatalog/page/eventcatalog?search=ACT053)")
        out, fixed, unverified = link_check.fix(text, self.seen)
        self.assertIs(out, text)
        self.assertEqual((fixed, unverified), ([], []))

    def test_added_trailing_hyphen_is_restored(self):
        # 末尾に「-」を足すと Speaker Deck・Qiita は 404 になるので、見た URL の書き方へ戻す
        right = "https://speakerdeck.com/nokomoro3/re-invent-ni-iku-mae-ni-shi-te-okitai-genchi-sanka-no-nouhau"
        out, fixed, unverified = link_check.fix(f"[Speaker Deck]({right}-)", self.seen)
        self.assertEqual(out, f"[Speaker Deck]({right})")
        self.assertEqual((fixed, unverified), ([{"from": right + "-", "to": right}], []))

    def test_dropped_trailing_hyphen_is_restored(self):
        # 本物の URL が「-」で終わるときに、書き写しで落とした場合も戻す
        seen = link_check.known_urls("https://event.jtbbwt.com/event/46a58fa2/a-")
        out, fixed, _ = link_check.fix("[JTB](https://event.jtbbwt.com/event/46a58fa2/a)", seen)
        self.assertEqual(out, "[JTB](https://event.jtbbwt.com/event/46a58fa2/a-)")
        self.assertEqual(len(fixed), 1)

    def test_next_line_hyphen_in_search_result_is_not_part_of_url(self):
        # 検索結果で改行が消え、次の行の「- [2026年]」が URL の後ろにつながっても、正しい書き方を残す
        right = "https://qiita.com/yakumo_09/items/5137e8456680e64ff2bc"
        seen = link_check.known_urls([{"toolResult": {"content": [{"text": f"（yakumo_09、2026-12-03） {right}- [2026年] 参加者の投稿によると"}]}}])
        text = f"[Qiita]({right})"
        out, fixed, _ = link_check.fix(text, seen)
        self.assertIs(out, text)
        self.assertEqual(fixed, [])
        out, fixed, _ = link_check.fix(f"[Qiita]({right}-)", seen)
        self.assertEqual(out, text)

    def test_real_trailing_hyphen_survives_joined_line(self):
        seen = link_check.known_urls("https://event.jtbbwt.com/event/46a58fa2/a-- [2026年] 次の行")
        out, _, _ = link_check.fix("[JTB](https://event.jtbbwt.com/event/46a58fa2/a)", seen)
        self.assertEqual(out, "[JTB](https://event.jtbbwt.com/event/46a58fa2/a-)")

    def test_trailing_slash_counts_as_same(self):
        text = "[Speaker Deck](https://speakerdeck.com/nokomoro3/re-invent-ni-iku-mae-ni-shi-te-okitai-genchi-sanka-no-nouhau/)"
        out, fixed, unverified = link_check.fix(text, self.seen)
        self.assertIs(out, text)
        self.assertEqual((fixed, unverified), ([], []))

    def test_unknown_or_ambiguous_links_are_kept_and_reported(self):
        # 見ていない URL も、候補が複数ある URL も、本文は変えずに知らせるだけ
        text = ("[note](https://note.com/someone/n/abcdef123) "
                "[公式](https://registration.awsevents.com/eventcatalog)")
        out, fixed, unverified = link_check.fix(text, self.seen)
        self.assertIs(out, text)
        self.assertEqual(fixed, [])
        self.assertEqual(len(unverified), 2)

    def test_different_page_with_same_last_name_is_not_swapped(self):
        seen = link_check.known_urls("https://aws.amazon.com/blogs/aws/expo-updates")
        text = "[AWS公式](https://aws.amazon.com/events/reinvent/expo-updates)"
        out, fixed, _ = link_check.fix(text, seen)
        self.assertIs(out, text)
        self.assertEqual(fixed, [])


if __name__ == "__main__":
    unittest.main()
