"""追加調査後の本文を画面と同じ規則で検査する。"""
import unittest
from run import judge

class RunnerTests(unittest.TestCase):
    def test_replacement_is_the_answer(self):
        events=[{'type':'text','text':'検索前の回答'}, {'type':'replace','text':'検索後の回答'}, {'type':'done'}]
        ng, _, info=judge({},events,200)
        self.assertEqual(ng,[])
        self.assertEqual(info['text'],'検索後の回答')

    def test_meet_minorun_accepts_2026_landmark(self):
        text='確実なのは、X の **@minorun365** に DM を送ることです。\n\n日中は Venetian の SWAG 受け取り会場の近く、去年まで Datadog の滑り台があった場所の上のあたりにいることが多いです。'
        events=[{'type':'tool','name':'search_2026'},{'type':'text','text':text},{'type':'done'}]
        ng, _, _=judge({'q':'みのるんと会うには？','meet_minorun':True},events,200)
        self.assertNotIn('現地でよく過ごす場所の目印が無い',ng)

    def test_answer_language_follows_question(self):
        en=[{'type':'text','text':'re:Invent is AWS\'s annual conference in Las Vegas.'},{'type':'done'}]
        ja=[{'type':'text','text':'re:Invent は AWS の年次カンファレンスです。'},{'type':'done'}]
        self.assertNotIn('英語の質問に日本語で答えた',judge({'q':'What is re:Invent?'},en,200)[0])
        self.assertIn('英語の質問に日本語で答えた',judge({'q':'What is re:Invent?'},ja,200)[0])
        self.assertIn('日本語の質問に英語で答えた',judge({'q':'Bedrockの最近の更新は？'},en,200)[0])
        self.assertEqual([],judge({'q':'Bedrockの最近の更新は？'},ja,200)[0])
