"""HTML として読めない URL（PDF・画像・Speaker Deck のページ）をモデルに見せて書き起こす（2026-11-29）。

実行：cd slides && SLIDES_BUCKET=x uv run -q --with-requirements requirements.txt python -m unittest discover -s ../tests/slides -t ../tests/slides
"""
import io
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "slides"))
os.environ.setdefault("SLIDES_BUCKET", "test-bucket")
import handler  # noqa: E402
import url_reader  # noqa: E402


def pdf(pages):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


class SniffTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(url_reader._sniff(b"%PDF-1.7 ...", "application/octet-stream"), "pdf")
        self.assertEqual(url_reader._sniff(b"\x89PNG\r\n\x1a\n....", ""), "png")
        self.assertEqual(url_reader._sniff(b"\xff\xd8\xff\xe0", ""), "jpeg")
        self.assertIsNone(url_reader._sniff(b"<!doctype html>", "text/html"))


class SpeakerDeckTest(unittest.TestCase):
    HTML = ('<img src="https://files.speakerdeck.com/presentations/ab12/slide_0.jpg">'
            '<a href="https://files.speakerdeck.com/presentations/ab12/my-deck.pdf">Download PDF</a>')

    def test_finds_pdf_on_deck_page(self):
        self.assertEqual(url_reader.speakerdeck_pdf("https://speakerdeck.com/u/my-deck", self.HTML),
                         "https://files.speakerdeck.com/presentations/ab12/my-deck.pdf")

    def test_other_sites_are_ignored(self):
        self.assertIsNone(url_reader.speakerdeck_pdf("https://example.com/u/my-deck", self.HTML))


class BedrockPartsTest(unittest.TestCase):
    def test_small_pdf_is_one_part(self):
        data = pdf(3)
        self.assertEqual(handler.bedrock_parts({"kind": "pdf", "data": data}), [(1, data)])

    def test_large_pdf_is_split_by_pages(self):
        with mock.patch.object(handler, "BEDROCK_DOC_BYTES", len(pdf(3))):
            parts = handler.bedrock_parts({"kind": "pdf", "data": pdf(8)})
        self.assertGreater(len(parts), 1)
        self.assertEqual(parts[0][0], 1)
        self.assertTrue(all(len(p) <= len(pdf(3)) for _, p in parts))
        self.assertEqual([f for f, _ in parts], sorted(f for f, _ in parts))


class ArticlePromptTest(unittest.TestCase):
    def test_pdf_url_becomes_article(self):
        text = "## p.1\n" + "資料の本文。" * 100
        with mock.patch.object(handler, "status"), \
                mock.patch.object(handler, "read_url", mock.AsyncMock(return_value={"status": "unavailable"})), \
                mock.patch.object(handler, "read_document", mock.AsyncMock(
                    return_value={"status": "ok", "kind": "pdf", "data": b"%PDF-", "url": "https://x/a.pdf"})), \
                mock.patch.object(handler, "parse_document", return_value=(text, {"input": 1, "output": 2, "model": "m"})), \
                mock.patch.object(handler, "read_with_browser") as browser:
            usage = []
            prompt, domain = handler.article_prompt("j", "https://x/a.pdf", "", usage)
        self.assertIn("資料の本文", prompt)
        self.assertEqual(domain, "x")
        self.assertEqual(usage, [{"input": 1, "output": 2, "model": "m"}])
        browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
