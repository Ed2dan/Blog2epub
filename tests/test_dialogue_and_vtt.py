#!/usr/bin/env python3
"""Offline tests for VTT cleaning and dialogue-turn building."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import importlib.util

from lib.vtt import dedupe_lines, parse_cues, to_paragraphs, vtt_to_text  # noqa: E402

_SPEC = importlib.util.spec_from_file_location(
    "build_dialogue_turns", ROOT / "scripts" / "build_dialogue_turns.py"
)
_MOD = importlib.util.module_from_spec(_SPEC)
assert _SPEC.loader is not None
_SPEC.loader.exec_module(_MOD)
build_turns = _MOD.main

SAMPLE_VTT = """WEBVTT

00:00:00.000 --> 00:00:02.000
Hello there

00:00:02.000 --> 00:00:04.000
Hello there
>> Welcome back to the show.

00:00:04.000 --> 00:00:07.000
Thanks for having me.
"""


class VttAndDialogueTests(unittest.TestCase):
    def test_vtt_to_text_dedupes_rolling_captions(self):
        text = vtt_to_text(SAMPLE_VTT)
        self.assertIn("Hello there", text)
        self.assertIn("Welcome back to the show.", text)
        self.assertEqual(text.count("Hello there"), 1)

    def test_paragraphs_split_on_speaker_change(self):
        paras = to_paragraphs(dedupe_lines(parse_cues(SAMPLE_VTT)))
        self.assertGreaterEqual(len(paras), 2)

    def test_build_dialogue_turns_from_labeled_zh(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            zh = tmp_path / "zh.txt"
            zh.write_text("[001] 主持人：欢迎回来。\n\n[002] 嘉宾：谢谢邀请。\n", encoding="utf-8")
            out_json = tmp_path / "turns.json"
            build_turns(["--zh", str(zh), "--out-json", str(out_json), "--title", "Demo"])
            data = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(data["paragraph_count"], 2)
            self.assertEqual(data["turns"][0]["speaker"], "HOST")
            self.assertEqual(data["turns"][1]["speaker"], "GUEST")
            self.assertEqual(data["voices"]["HOST"], "zh-CN-YunjianNeural")
            self.assertEqual(data["voices"]["GUEST"], "zh-CN-XiaoxiaoNeural")


if __name__ == "__main__":
    unittest.main()
