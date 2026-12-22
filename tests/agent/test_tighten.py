"""長すぎる回答を補助モデルで削る（agent/tighten.py）。npm run test:agent で走る。"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent"))

import tighten  # noqa: E402

BLOG = "https://aws.amazon.com/blogs/machine-learning/agentcore-example/"
NEWS = "https://x.com/minorun365/status/1"
# 12/1 の点検で405字だった型（記事を1つ頼まれて、記事の中身を長く説明した）
LONG = ("最近出た記事では、AgentCore の新しい機能を紹介したものがあります。[AWS公式ブログ](" + BLOG + ")"
        + "この記事は、エージェントを本番で動かすときの監視と評価の仕組みを順に説明しています。" * 6
        + "気になる方はぜひ読んでみてください。")
SHORT = "最近の記事では、AgentCore でエージェントを本番で動かすときの監視と評価を説明したものがあります。[AWS公式ブログ](" + BLOG + ")"


class Size(unittest.TestCase):
    def test_links_are_not_counted(self):
        self.assertEqual(tighten.size("あいう[AWS公式](" + BLOG + ")えお"), 5)

    def test_long_link_label_is_counted(self):
        title = "Enable AI agents to pay for AWS Marketplace x402 products with Amazon Bedrock AgentCore payments"
        self.assertEqual(tighten.size("[" + title + "](" + BLOG + ")です"), len(title.replace(" ", "")) + 2)

    def test_short_answer_is_left_alone(self):
        with mock.patch.object(tighten.topics, "_ask") as ask:
            self.assertIsNone(tighten.tighten("記事を1つ", SHORT))
        ask.assert_not_called()


class Tighten(unittest.TestCase):
    def run_with(self, out, text=LONG, en=False):
        with mock.patch.object(tighten.topics, "_ask", return_value=out):
            return tighten.tighten("AWS公式ブログで最近出たAgentCoreの記事を1つ教えて", text, en)

    def test_long_answer_is_replaced(self):
        self.assertGreater(tighten.size(LONG), tighten.TRIGGER_JA)
        self.assertEqual(self.run_with(SHORT), SHORT)

    def test_keep_leaves_answer(self):
        self.assertIsNone(self.run_with("KEEP"))

    def test_new_link_is_rejected(self):
        self.assertIsNone(self.run_with(SHORT + "[速報](" + NEWS + ")"))

    def test_dropping_every_link_is_rejected(self):
        self.assertIsNone(self.run_with("AgentCore の監視と評価を説明した記事があります。"))

    def test_still_long_is_rejected(self):
        self.assertIsNone(self.run_with(LONG[:-5]))

    def test_second_try_after_dropping_links(self):
        with mock.patch.object(tighten.topics, "_ask", side_effect=["AgentCore の監視と評価を説明した記事があります。", SHORT]) as ask:
            self.assertEqual(tighten.tighten("記事を1つ", LONG), SHORT)
        self.assertIn("少なくとも1つ", ask.call_args.args[1])

    def test_much_shorter_but_over_limit_is_used(self):
        over = "AgentCore の記事です。" + "本番の監視と評価を順に説明しています。" * 9 + "[AWS公式ブログ](" + BLOG + ")"
        self.assertGreater(tighten.size(over), tighten.LIMIT_JA * 1.07)
        self.assertLess(tighten.size(over), tighten.size(LONG) * 0.8)
        self.assertEqual(self.run_with(over), over)

    def test_model_error_leaves_answer(self):
        with mock.patch.object(tighten.topics, "_ask", side_effect=RuntimeError("down")):
            self.assertIsNone(tighten.tighten("q", LONG))

    def test_english_is_measured_in_words(self):
        long_en = ("The newest post walks through running agents in production with monitoring and evaluation. " * 8
                   + "[AWS Blog](" + BLOG + ")")
        short_en = "The newest post covers monitoring and evaluating agents in production. [AWS Blog](" + BLOG + ")"
        self.assertTrue(tighten.needed(long_en, en=True))
        self.assertEqual(self.run_with(short_en, long_en, en=True), short_en)


if __name__ == "__main__":
    unittest.main()
