"""パックの指示文の版（agent/pack.py）：イメージの版と S3 の版の選び方、書き出しがコードとずれていないこと。"""
import importlib
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pack
import prompt
import research
import topics

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "knowledge" / "tools"))
pack_bundle = importlib.import_module("pack_bundle")


class FakeS3:
    def __init__(self, objects):
        self.objects = objects
        self.calls = 0

    def get_object(self, Bucket, Key):
        self.calls += 1
        if Key not in self.objects:
            raise RuntimeError("NoSuchKey")
        body = self.objects[Key]
        return {"Body": mock.Mock(read=lambda: body if isinstance(body, bytes) else json.dumps(body).encode())}


def s3_with(built, values, pointer_built=None):
    return FakeS3({
        pack.POINTER: {"built": pointer_built or built, "key": "pack/agent/x.json"},
        "pack/agent/x.json": {"built": built, "values": values},
    })


class Refresh(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.multiple(pack, BUCKET="b", BUILT="2026-11-30T00:00:00Z", SOURCE="image", VALUES={}, _checked=0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_newer_s3_version_replaces_texts(self):
        self.assertTrue(pack.refresh(s3_with("2026-11-30T01:00:00Z", {"topics.JUDGE": "新しい判定"}), now=100))
        self.assertEqual(pack.SOURCE, "s3")
        self.assertEqual(pack.value("topics.JUDGE", topics.JUDGE), "新しい判定")
        # S3 の版に無いキーは、コードの中の値のまま
        self.assertEqual(pack.value("research.CHECK", research.CHECK), research.CHECK)

    def test_same_or_older_version_keeps_code_values(self):
        for built in ("2026-11-30T00:00:00Z", "2026-11-29T23:00:00Z"):
            pack._checked = 0.0
            self.assertFalse(pack.refresh(s3_with(built, {"topics.JUDGE": "古い"}), now=100))
        self.assertEqual(pack.SOURCE, "image")
        self.assertEqual(pack.value("topics.JUDGE", topics.JUDGE), topics.JUDGE)

    def test_broken_or_missing_data_keeps_code_values(self):
        cases = [FakeS3({}), s3_with("2026-11-30T01:00:00Z", {"x": 1}, pointer_built="2026-11-30T02:00:00Z"),
                 FakeS3({pack.POINTER: {"built": "2026-11-30T01:00:00Z", "key": "k"}, "k": b"{not json"})]
        for s3 in cases:
            pack._checked = 0.0
            with mock.patch("builtins.print"):
                self.assertFalse(pack.refresh(s3, now=100))
        self.assertEqual(pack.SOURCE, "image")

    def test_checks_s3_at_most_once_a_minute(self):
        s3 = s3_with("2026-11-29T00:00:00Z", {})
        pack.refresh(s3, now=100)
        pack.refresh(s3, now=130)
        self.assertEqual(s3.calls, 1)
        pack.refresh(s3, now=161)
        self.assertEqual(s3.calls, 2)

    def test_wrong_type_falls_back(self):
        pack.refresh(s3_with("2026-11-30T01:00:00Z", {"prompt.BASE": ["not", "text"]}), now=100)
        self.assertEqual(pack.value("prompt.BASE", prompt.BASE), prompt.BASE)

    def test_promos_follow_s3_version(self):
        pack.refresh(s3_with("2026-11-30T01:00:00Z", {"prompt.promos": [["# 新しい催し", "2026-12-10T00:00:00+00:00"]]}), now=100)
        now = datetime(2026, 12, 5, tzinfo=timezone.utc)
        self.assertIn("# 新しい催し", prompt.dynamic([], None, now=now))
        self.assertNotIn("# 新しい催し", prompt.dynamic([], None, now=datetime(2026, 12, 11, tzinfo=timezone.utc)))

    def test_no_bucket_never_reads(self):
        pack.BUCKET = ""
        s3 = s3_with("2026-11-30T01:00:00Z", {})
        self.assertFalse(pack.refresh(s3, now=100))
        self.assertEqual(s3.calls, 0)


class TopicPhase(unittest.TestCase):
    def test_phase_is_kept_when_text_comes_from_s3(self):
        calls = []
        ledger = mock.Mock()
        ledger.end.side_effect = lambda model, phase, tokens, failed: calls.append(phase)
        with mock.patch.object(topics.usage, "CURRENT", mock.Mock(get=lambda: ledger)), \
                mock.patch.object(topics.fallback, "ask_text", return_value=("[]", {})):
            topics._ask("S3 から来た別の文", "q", 300, "suggest")
            topics._ask("", "q", 300, "topic")
        # 文の中身（S3 の版・公開版の空の文）に関係なく、渡した段階で記録する
        self.assertEqual(calls, ["suggest", "topic"])


class TurnFlagLoader(unittest.TestCase):
    def test_turn_flag_reads_with_the_same_loader(self):
        # 読み方を2つに分けない。agent/pack.py を直したら infra/lambda/turn-flag/pack.py へも同じ中身を置く
        self.assertEqual((ROOT / "agent/pack.py").read_text(), (ROOT / "infra/lambda/turn-flag/pack.py").read_text())


@unittest.skipUnless(pack_bundle.OUT.exists(), "agent/pack.json が無い（公開版）")
class Bundle(unittest.TestCase):
    def test_pack_json_matches_code(self):
        # 指示文の .py を直したら、knowledge/tools/pack_bundle.py build で agent/pack.json を書き直す
        self.assertEqual(pack_bundle.current()["values"], pack_bundle.values(),
                         "agent/pack.json がいまのコードと違います。pack_bundle.py build を流してください")

    def test_turn_flag_has_same_version(self):
        # 保存後の見張り（turn-flag の Lambda）も同じ版を読む。写しは build が書く
        self.assertTrue(pack_bundle.copies_match(), "infra/lambda/turn-flag/pack.json が agent/pack.json と違います。pack_bundle.py build を流してください")

    def test_image_version_is_the_pack_json(self):
        self.assertEqual(json.loads(pack_bundle.OUT.read_text())["built"], importlib.reload(pack).BUILT)


if __name__ == "__main__":
    unittest.main()
