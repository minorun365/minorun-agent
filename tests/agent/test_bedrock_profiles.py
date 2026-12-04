"""このアプリ専用の推論プロファイルへの差し替え（2026-12-04）。送る modelId だけを替え、設定・記録・自動キャッシュは元の名前のまま"""
import unittest
from unittest import mock

import settings
import usage

ARN = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/abc123"
SONNET = "global.anthropic.claude-sonnet-5-5"


class Profiles(unittest.TestCase):
    def test_request_uses_profile_but_config_keeps_model_name(self):
        with mock.patch.dict(settings.BEDROCK_PROFILES, {SONNET: ARN}, clear=True):
            model = usage.MeteredModel(model_id=SONNET, region_name="us-west-2")
            request = model.format_request([{"role": "user", "content": [{"text": "hi"}]}])
        self.assertEqual(request["modelId"], ARN)
        self.assertEqual(model.config["model_id"], SONNET)

    def test_auto_cache_stays_on_with_profile(self):
        # Strands は model_id に claude が入るかで自動キャッシュを決める。ARN を設定に入れると外れてしまう
        from strands.models import CacheConfig
        with mock.patch.dict(settings.BEDROCK_PROFILES, {SONNET: ARN}, clear=True):
            model = usage.MeteredModel(model_id=SONNET, region_name="us-west-2", cache_config=CacheConfig(strategy="auto"))
            self.assertEqual(model._cache_strategy, "anthropic")

    def test_unmapped_model_is_sent_as_is(self):
        with mock.patch.dict(settings.BEDROCK_PROFILES, {}, clear=True):
            self.assertEqual(settings.bedrock_id(SONNET), SONNET)


if __name__ == "__main__":
    unittest.main()
