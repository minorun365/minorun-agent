"""監視ページが、このアプリ専用の推論プロファイルの分だけで Bedrock の費用を数えること（2026-12-04）"""
import datetime
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "infra/lambda/usage-page"))
import bedrock_profiles  # noqa: E402

JST = datetime.timezone(datetime.timedelta(hours=9))


def h(hour):
    return datetime.datetime(2026, 12, 4, hour, tzinfo=JST)


class FakeBedrock:
    def list_inference_profiles(self, **kwargs):
        assert kwargs["typeEquals"] == "APPLICATION"
        return {"inferenceProfileSummaries": [
            {"inferenceProfileName": "minorun-agent-agent-answer", "inferenceProfileId": "ans1", "status": "ACTIVE",
             "createdAt": datetime.datetime(2026, 12, 3, 18, 20, tzinfo=datetime.timezone.utc),
             "models": [{"modelArn": "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-sonnet-5-5"}]},
            {"inferenceProfileName": "minorun-agent-slides-writer", "inferenceProfileId": "op1", "status": "ACTIVE",
             "createdAt": datetime.datetime(2026, 12, 3, 18, 30, tzinfo=datetime.timezone.utc),
             "models": [{"modelArn": "arn:aws:bedrock:us-east-1::foundation-model/anthropic.claude-opus-5-5"}]},
            # 別のアプリのプロファイルは数えない
            {"inferenceProfileName": "other-app", "inferenceProfileId": "x", "status": "ACTIVE",
             "createdAt": datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc),
             "models": [{"modelArn": "arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-opus-5-5"}]},
        ]}


class Profiles(unittest.TestCase):
    def setUp(self):
        bedrock_profiles._cache.update(at=0.0, value=None)

    def test_load_keeps_only_this_app_and_groups_by_model(self):
        got = bedrock_profiles.load(FakeBedrock())
        self.assertEqual({k: [p for p, _ in v] for k, v in got.items()}, {"sonnet": ["ans1"], "opus": ["op1"]})

    def test_cutover_is_the_hour_the_first_profile_was_made(self):
        got = bedrock_profiles.load(FakeBedrock())
        self.assertEqual(bedrock_profiles.cutover(got, "sonnet", JST), h(3))
        self.assertIsNone(bedrock_profiles.cutover(got, "haiku", JST))

    def test_merge_uses_account_total_before_and_profile_after(self):
        system = {h(1): 100.0, h(3): 50.0, h(5): 999.0}   # 5時の999は別作業の分
        app = {h(3): 7.0, h(5): 3.0}
        self.assertEqual(bedrock_profiles.merge(system, app, h(3)), {h(1): 100.0, h(3): 57.0, h(5): 3.0})
        self.assertEqual(bedrock_profiles.merge(system, app, None), system)


if __name__ == "__main__":
    unittest.main()
