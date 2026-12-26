#!/usr/bin/env python3
"""Compile every module and confirm each CLI prints --help."""
from __future__ import annotations

import py_compile
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = [
    "scripts/fetch_playlist_subs.py",
    "scripts/translate_podcast.py",
    "scripts/translate_article.py",
    "scripts/build_dialogue_turns.py",
    "scripts/dub.py",
    "scripts/dub_dialogue.py",
    "scripts/dub_article.py",
]
MODULES = [
    "lib/keys.py",
    "lib/vtt.py",
    "lib/transcripts.py",
    "lib/translate_common.py",
    "lib/dubbing.py",
]


class CliHelpTests(unittest.TestCase):
    def test_py_compile(self):
        for rel in MODULES + SCRIPTS:
            py_compile.compile(str(ROOT / rel), doraise=True)

    def test_help(self):
        for rel in SCRIPTS:
            proc = subprocess.run(
                [sys.executable, str(ROOT / rel), "--help"],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
            )
            self.assertEqual(proc.returncode, 0, msg=f"{rel} --help failed: {proc.stderr}")
            self.assertIn("usage:", proc.stdout.lower() + proc.stderr.lower())

    def test_list_methods_default_order(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/fetch_playlist_subs.py"), "--list-methods"],
            capture_output=True,
            text=True,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("yt-dlp,tubealfred,invidious,youtube-transcript-api", proc.stdout)


if __name__ == "__main__":
    unittest.main()
