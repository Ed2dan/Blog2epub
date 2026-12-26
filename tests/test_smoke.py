#!/usr/bin/env python3
"""Offline smoke tests: imports, CLI help, portable paths, EPUB packaging."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HARDCODED_PATH_MARKERS = ("/workspace/", "/workspace\\")
SOURCE_GLOBS = [
    "run.py",
    "palladium/*.py",
    "scholars_stage/*.py",
    "common/*.py",
]


def iter_source_files():
    for pattern in SOURCE_GLOBS:
        yield from ROOT.glob(pattern)


class SmokeTests(unittest.TestCase):
    def test_python_syntax(self):
        for path in iter_source_files():
            source = path.read_text(encoding="utf-8")
            ast.parse(source, filename=str(path))

    def test_imports(self):
        import common.epub  # noqa: F401
        import common.http  # noqa: F401
        import common.validate  # noqa: F401
        import palladium.build  # noqa: F401
        import palladium.fetch  # noqa: F401
        import scholars_stage.build  # noqa: F401
        import scholars_stage.fetch  # noqa: F401
        import run  # noqa: F401

    def test_cli_help(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "run.py"), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--site", result.stdout)
        self.assertIn("--data-dir", result.stdout)
        self.assertIn("--output-dir", result.stdout)
        self.assertIn("--force-refetch", result.stdout)
        self.assertIn("--validate", result.stdout)
        self.assertIn("scholars-stage", result.stdout)

    def test_no_hardcoded_workspace_paths(self):
        offenders = []
        for path in iter_source_files():
            text = path.read_text(encoding="utf-8")
            for marker in HARDCODED_PATH_MARKERS:
                if marker in text:
                    offenders.append(f"{path}: {marker}")
        self.assertEqual(offenders, [])

    def test_no_hardcoded_archive_counts_or_years_in_titles(self):
        banned = ["2018–2026", "2008–2026", "Complete Archive (2018", "Complete Archive (2008"]
        offenders = []
        for path in iter_source_files():
            text = path.read_text(encoding="utf-8")
            for token in banned:
                if token in text:
                    offenders.append(f"{path}: {token}")
            if "len(arts) == 604" in text or "len(arts) == 472" in text:
                offenders.append(f"{path}: hardcoded article count assertion")
        self.assertEqual(offenders, [])

    def test_dynamic_book_title(self):
        from common.epub import book_title, year_span

        dates = ["2024-01-02", "2018-05-06", "2021-12-31"]
        self.assertEqual(year_span(dates), "2018–2024")
        self.assertEqual(
            book_title("Palladium Magazine", dates),
            "Palladium Magazine: Complete Archive (2018–2024)",
        )

    def test_palladium_comment_stripping_and_epub_build(self):
        from palladium.build import build_epub

        html = """<!DOCTYPE html>
<html><body class="single-post">
<article id="post-1" class="post type-post">
<h1 class="entry-title">Sample Essay</h1>
<div class="entry-content">
<p>First paragraph of the article body with enough words to pass the short-chapter check easily.</p>
<p>Second paragraph continues the argument in plain prose.</p>
<div id="comments" class="comments-area"><p>Leave a comment: this must not appear.</p></div>
<div class="jp-relatedposts">Related posts junk</div>
</div>
<div class="author-bio"><p>Author bio kept separately.</p></div>
</article>
</body></html>
"""
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            cache_dir = data_dir / "html_cache"
            cache_dir.mkdir(parents=True)
            (cache_dir / "1.html").write_text(html, encoding="utf-8")
            articles = [{
                "index": 1,
                "date": "2021-06-15",
                "title": "Sample Essay",
                "authors": ["Ada Writer"],
                "url": "https://www.palladiummag.com/2021/06/15/sample-essay/",
                "category": "articles",
                "post_id": 1,
            }]
            (data_dir / "articles.json").write_text(json.dumps(articles), encoding="utf-8")
            epub_path = Path(tmp) / "sample.epub"
            build_epub(str(data_dir), str(epub_path), cache_dir=str(cache_dir))
            self.assertTrue(epub_path.is_file())
            with zipfile.ZipFile(epub_path) as archive:
                chapter = archive.read("OEBPS/chap_001.xhtml").decode("utf-8")
                title = archive.read("OEBPS/title.xhtml").decode("utf-8")
                nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
            self.assertIn("First paragraph of the article body", chapter)
            self.assertNotIn("Leave a comment", chapter)
            self.assertNotIn("Related posts junk", chapter)
            self.assertIn("2021", title)
            self.assertIn("Complete Archive (2021)", title)
            self.assertIn("<span>2021</span>", nav)

            from common.validate import validate_epub
            report = validate_epub(str(epub_path), str(data_dir / "epub_chapters.json"))
            self.assertTrue(report["ok"], report)

    def test_scholars_stage_rest_content_excludes_comments(self):
        from scholars_stage.build import build_epub

        articles = [{
            "index": 1,
            "date": "2019-03-04",
            "title": "Stage Sample",
            "url": "https://scholars-stage.org/stage-sample/",
            "id": 42,
        }]
        posts = [{
            "id": 42,
            "date": "2019-03-04T12:00:00",
            "link": "https://scholars-stage.org/stage-sample/",
            "title": {"rendered": "Stage Sample"},
            "content": {"rendered": (
                "<p>This is the article body from the WordPress REST API with enough words to count.</p>"
                "<div id='comments'><p>Reader comment must vanish.</p></div>"
            )},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "articles.json").write_text(json.dumps(articles), encoding="utf-8")
            (data_dir / "posts.json").write_text(json.dumps(posts), encoding="utf-8")
            epub_path = Path(tmp) / "stage.epub"
            build_epub(str(data_dir), str(epub_path))
            with zipfile.ZipFile(epub_path) as archive:
                chapter = archive.read("OEBPS/chap_001.xhtml").decode("utf-8")
                title = archive.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn("article body from the WordPress REST API", chapter)
            self.assertNotIn("Reader comment must vanish", chapter)
            self.assertIn("Complete Archive (2019)", title)

            from common.validate import validate_epub
            report = validate_epub(str(epub_path), str(data_dir / "epub_build_meta.json"))
            self.assertTrue(report["ok"], report)

    def test_palladium_html_cache_reuse(self):
        from palladium.build import download_html

        articles = [{
            "post_id": 99,
            "url": "https://www.palladiummag.com/2020/01/01/cached/",
        }]
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            cached = cache / "99.html"
            cached.write_text("<html>cached</html>", encoding="utf-8")
            summary = download_html(articles, str(cache), force_refetch=False, delay=0)
            self.assertEqual(summary["reused"], 1)
            self.assertEqual(summary["downloaded"], 0)
            self.assertEqual(cached.read_text(encoding="utf-8"), "<html>cached</html>")


if __name__ == "__main__":
    unittest.main()
