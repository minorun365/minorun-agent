"""アラームのメール：件名が日本語で、作成直後の OK では送らないことを確かめる。"""
import importlib.util
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

APP = 'みのるんエージェント'


class AlarmMailTests(unittest.TestCase):
    def setUp(self):
        self.sns = MagicMock()
        env = dict(APP_NAME=APP, TOPIC_ARN='topic', DASHBOARD_URL='https://example.com/dashboard')
        p = patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        with patch.dict(sys.modules, {'boto3': types.SimpleNamespace(client=lambda *a, **k: self.sns)}):
            spec = importlib.util.spec_from_file_location('alarm_mail_test', Path(__file__).resolve().parents[2] / 'infra/lambda/alarm-mail/alarm_mail.py')
            self.m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.m)

    def send(self, before, after, name=f'{APP}｜会話の判定が遅れている'):
        self.m.handler({'alarmData': {
            'alarmName': name,
            'state': {'value': after, 'timestamp': '2026-01-04T16:00:00.000+0000'},
            'previousState': {'value': before},
            'configuration': {'description': '会話の判定が5分を超えて遅れている'},
        }}, None)
        return self.sns.publish.call_args.kwargs if self.sns.publish.called else None

    def test_new_alarm_is_silent(self):
        self.assertIsNone(self.send('INSUFFICIENT_DATA', 'OK'))

    def test_alarm(self):
        sent = self.send('OK', 'ALARM')
        self.assertEqual(sent['Subject'], f'{APP}｜会話の判定が遅れている')
        self.assertIn('01/05（月）01:00', sent['Message'])
        self.assertIn('5分を超えて遅れている', sent['Message'])

    def test_first_judgement_can_be_alarm(self):
        self.assertIsNotNone(self.send('INSUFFICIENT_DATA', 'ALARM'))

    def test_recovery(self):
        self.assertEqual(self.send('ALARM', 'OK')['Subject'], f'{APP}｜【復旧】会話の判定が遅れている')

    def test_cost_alarm_has_japanese_subject(self):
        self.assertEqual(self.send('OK', 'ALARM', 'minorun-agent-estimated-cost')['Subject'], f'{APP}｜今日の費用が目安を超えた')

    def test_publish_failure_is_raised(self):
        self.sns.publish.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            self.send('OK', 'ALARM')


if __name__ == '__main__':
    unittest.main()
