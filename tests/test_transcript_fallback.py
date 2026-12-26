#!/usr/bin/env python3
"""Unit tests for the YouTube transcript 4-tier fallback order."""
from __future__ import annotations

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.transcripts import (  # noqa: E402
    DEFAULT_METHODS,
    FetchConfig,
    FetchResult,
    classify_source,
    fetch_transcript,
    parse_methods,
    tubealfred_configured,
    tubealfred_fetch,
)


def ok_result(method: str) -> FetchResult:
    chosen = {"label": "en", "code": "en", "auto": False, "vtt": "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nHello\n"}
    return FetchResult([chosen], chosen, method)


def fail_result(method: str, error: str = "failed") -> FetchResult:
    return FetchResult(None, None, method, error)


class TranscriptFallbackTests(unittest.TestCase):
    def test_default_method_order(self):
        self.assertEqual(
            list(DEFAULT_METHODS),
            ["yt-dlp", "tubealfred", "invidious", "youtube-transcript-api"],
        )
        self.assertEqual(parse_methods(None), list(DEFAULT_METHODS))
        self.assertEqual(
            parse_methods("yt-dlp,tubealfred,invidious,youtube-transcript-api"),
            list(DEFAULT_METHODS),
        )

    def test_methods_override(self):
        self.assertEqual(
            parse_methods("youtube-transcript-api,yt-dlp"),
            ["youtube-transcript-api", "yt-dlp"],
        )

    def test_classify_video_and_playlist(self):
        self.assertEqual(classify_source("dQw4w9WgXcQ"), ("video", "dQw4w9WgXcQ"))
        self.assertEqual(
            classify_source("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("video", "dQw4w9WgXcQ"),
        )
        kind, ident = classify_source("https://www.youtube.com/playlist?list=PLabc1234567890")
        self.assertEqual(kind, "playlist")
        self.assertEqual(ident, "PLabc1234567890")

    def test_ytdlp_success_skips_later_methods(self):
        calls = []

        def ytdlp(*_a, **_k):
            calls.append("yt-dlp")
            return ok_result("yt-dlp")

        def boom(name):
            def _inner(*_a, **_k):
                calls.append(name)
                raise AssertionError(f"{name} should not run")

            return _inner

        providers = {
            "yt-dlp": ytdlp,
            "tubealfred": boom("tubealfred"),
            "invidious": boom("invidious"),
            "youtube-transcript-api": boom("youtube-transcript-api"),
        }
        with tempfile.TemporaryDirectory() as tmp:
            result, _errors = fetch_transcript(
                "dQw4w9WgXcQ", "Title", Path(tmp), FetchConfig(), providers=providers
            )
        self.assertEqual(result.method, "yt-dlp")
        self.assertEqual(calls, ["yt-dlp"])

    def test_fallback_order_when_each_method_fails(self):
        calls = []

        def tracker(name, result):
            def _inner(*_a, **_k):
                calls.append(name)
                return result

            return _inner

        providers = {
            "yt-dlp": tracker("yt-dlp", fail_result("yt-dlp")),
            "tubealfred": tracker("tubealfred", fail_result("tubealfred")),
            "invidious": tracker("invidious", fail_result("invidious")),
            "youtube-transcript-api": tracker("youtube-transcript-api", ok_result("youtube-transcript-api")),
        }
        with tempfile.TemporaryDirectory() as tmp:
            result, errors = fetch_transcript(
                "dQw4w9WgXcQ", "Title", Path(tmp), FetchConfig(), providers=providers
            )
        self.assertEqual(calls, ["yt-dlp", "tubealfred", "invidious", "youtube-transcript-api"])
        self.assertEqual(result.method, "youtube-transcript-api")
        self.assertTrue(result.chosen)
        self.assertTrue(any(item.startswith("yt-dlp:") for item in errors))

    def test_tubealfred_skipped_when_not_configured(self):
        config = FetchConfig(tubealfred_cmd=None, tubealfred_url=None)
        with patch.dict("os.environ", {"TUBEALFRED_CMD": "", "TUBEALFRED_API_URL": ""}, clear=False):
            self.assertFalse(tubealfred_configured(config))
            buf = io.StringIO()
            with patch("lib.transcripts.log", side_effect=lambda *a: buf.write(" ".join(str(x) for x in a) + "\n")):
                result = tubealfred_fetch("dQw4w9WgXcQ", "Title", config)
        self.assertTrue(result.skipped)
        self.assertIn("TubeAlfred is not configured", buf.getvalue())
        self.assertIn("skipping to the next method", buf.getvalue())

    def test_unconfigured_tubealfred_falls_through_to_invidious(self):
        calls = []

        def ytdlp(*_a, **_k):
            calls.append("yt-dlp")
            return fail_result("yt-dlp")

        def invidious(*_a, **_k):
            calls.append("invidious")
            return ok_result("invidious")

        def yta(*_a, **_k):
            calls.append("youtube-transcript-api")
            raise AssertionError("youtube-transcript-api should not run")

        providers = {
            "yt-dlp": ytdlp,
            "invidious": invidious,
            "youtube-transcript-api": yta,
        }
        config = FetchConfig()
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"TUBEALFRED_CMD": "", "TUBEALFRED_API_URL": ""}, clear=False):
                result, _errors = fetch_transcript(
                    "dQw4w9WgXcQ", "Title", Path(tmp), config, providers=providers
                )
        self.assertEqual(result.method, "invidious")
        self.assertEqual(calls, ["yt-dlp", "invidious"])


if __name__ == "__main__":
    unittest.main()
