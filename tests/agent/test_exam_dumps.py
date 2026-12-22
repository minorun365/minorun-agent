import unittest
from unittest.mock import patch
import tools

DUMP = {"title": "AIB-C01 study guide", "url": "https://dumpsgate.com/aws-aib-c01-study-guide/", "text": "x", "description": "x"}
DUMP2 = {"title": "AWS exam", "url": "https://www.examtopics.com/exams/amazon/", "text": "x", "description": "x"}
OFFICIAL = {"title": "AWS Certified", "url": "https://aws.amazon.com/certification/", "text": "y", "description": "y"}


class ExamDumps(unittest.TestCase):
    """認定試験の流出問題サイトを、Web 検索3種の結果から落とす。"""

    def test_search_web_drops_dump_sites(self):
        with patch.object(tools, "_call", return_value={"results": [DUMP, OFFICIAL, DUMP2]}):
            urls = [r["url"] for r in tools.search_web._tool_func("AIB 勉強法")["results"]]
        self.assertEqual(urls, [OFFICIAL["url"]])

    def test_brave_searches_drop_dump_sites(self):
        with patch.object(tools, "_brave", return_value={"web": {"results": [DUMP2, OFFICIAL, DUMP]}}):
            for fn in (tools.search_recent, tools.search_japanese):
                urls = [r["url"] for r in fn._tool_func("AIB")["results"]]
                self.assertEqual(urls, [OFFICIAL["url"]])

    def test_ordinary_hosts_are_kept(self):
        for url in ("https://qiita.com/x", "https://aws.amazon.com/certification/", "https://dev.classmethod.jp/a", ""):
            self.assertFalse(tools._exam_dump(url))


if __name__ == "__main__":
    unittest.main()
