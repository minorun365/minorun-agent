"""長期記憶の会話イベントと控えが混在するセッションの復元。"""
import base64
import gzip
import json
import unittest
from unittest.mock import patch
import store

def snapshot(at, text):
    value = {'messages': [{'role': 'user', 'content': [{'text': text}]}], 'state': {}}
    blob = {'kind': 'snapshot', 'gz': base64.b64encode(gzip.compress(json.dumps(value).encode())).decode()}
    return {'eventTimestamp': at, 'payload': [{'blob': json.dumps(blob)}]}, value

class SnapshotTests(unittest.TestCase):
    def test_latest_snapshot_across_pages_ignores_newer_conversation(self):
        old, _ = snapshot(1, '前の質問')
        newest, expected = snapshot(3, '今回の質問')
        conversation = {'eventTimestamp': 4, 'payload': [{'conversational': {'role': 'USER'}}]}
        with patch.object(store, 'MEMORY_ID', 'memory'), patch.object(store, '_memory') as memory:
            memory.list_events.side_effect = [
                {'events': [conversation, old], 'nextToken': 'next'},
                {'events': [newest]},
            ]
            self.assertEqual(store.load_snapshot('actor', 'session'), expected)
            self.assertEqual(memory.list_events.call_args.kwargs['nextToken'], 'next')

    def test_conversation_without_snapshot_is_not_restorable(self):
        with patch.object(store, 'MEMORY_ID', 'memory'), patch.object(store, '_memory') as memory:
            memory.list_events.return_value = {'events': [{'eventTimestamp': 1, 'payload': [{'conversational': {}}]}]}
            self.assertIsNone(store.load_snapshot('actor', 'session'))


class RedactedReasoningTests(unittest.TestCase):
    """Ergo の伏せた思考（bytes）を含む会話も控えにでき、読み戻すと bytes に戻る。"""

    def test_bytes_round_trip(self):
        messages = [{'role': 'assistant', 'content': [
            {'reasoningContent': {'redactedContent': b'\x00\x01secret'}}, {'text': '答え'}]}]
        with self.assertRaises(TypeError):
            json.dumps(messages)
        with patch.object(store, 'MEMORY_ID', 'memory'), patch.object(store, '_memory') as memory:
            store.save_snapshot('actor', 'session', messages, {'turns': 1})
            payload = memory.create_event.call_args.kwargs['payload']
            memory.list_events.return_value = {'events': [{'eventTimestamp': 1, 'payload': payload}]}
            restored = store.load_snapshot('actor', 'session')
        self.assertEqual(restored['messages'], messages)
        self.assertEqual(len(json.dumps(store.json_safe(messages))) > 0, True)
