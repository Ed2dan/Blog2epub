#!/usr/bin/env python3
"""Two-voice dialogue dubbing with edge-tts + ffmpeg.

Reads dialogue-turns JSON (from translate_podcast.py or build_dialogue_turns.py),
synthesizes every paragraph with its speaker voice, trims silence, normalizes
loudness, inserts pauses, and writes one MP3.

Default voices: HOST zh-CN-YunjianNeural, GUEST zh-CN-XiaoxiaoNeural.
Override with --host-voice / --guest-voice, e.g. Yunjian + Yunxi.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.dubbing import (  # noqa: E402
    concat_wavs,
    duration_seconds,
    encode_mp3,
    mp3_to_normalized_wav,
    synthesize,
    verify_mp3,
    write_silence,
)

SWITCH_MS = 400
SAME_MS = 180
LEAD_MS = 300
TAIL_MS = 800


def mean_volume(path: Path) -> float:
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(path), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    match = re.search(r"mean_volume:\s*(-?[0-9.]+)\s*dB", proc.stderr)
    return float(match.group(1)) if match else 0.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--turns-json", required=True)
    parser.add_argument("--out-mp3", required=True)
    parser.add_argument("--work-dir", default="")
    parser.add_argument("--host-voice", default="", help="override HOST/HOST1 voice")
    parser.add_argument("--guest-voice", default="", help="override GUEST/HOST2 voice")
    parser.add_argument("--workers", type=int, default=4)
    return parser.parse_args(argv)


def speaker_bucket(speaker: str) -> str:
    value = (speaker or "").upper()
    if value in {"HOST", "HOST1"}:
        return "HOST"
    return "GUEST"


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    data = json.loads(Path(args.turns_json).read_text(encoding="utf-8"))
    paras = [para for turn in data["turns"] for para in turn["paragraphs"]]
    voices = data.get("voices") or {}
    host_voice = args.host_voice or voices.get("HOST") or voices.get("HOST1") or "zh-CN-YunjianNeural"
    guest_voice = args.guest_voice or voices.get("GUEST") or voices.get("HOST2") or "zh-CN-XiaoxiaoNeural"
    for para in paras:
        bucket = speaker_bucket(para.get("speaker") or "")
        para["voice"] = host_voice if bucket == "HOST" else guest_voice
        if "para" not in para:
            para["para"] = paras.index(para) + 1

    work = Path(args.work_dir) if args.work_dir else Path(str(args.out_mp3) + ".chunks")
    work.mkdir(parents=True, exist_ok=True)
    final = Path(args.out_mp3)
    final.parent.mkdir(parents=True, exist_ok=True)
    print(f"Loaded {len(paras)} paragraphs across {len(data['turns'])} turns", flush=True)

    def synth(para):
        idx = para["para"]
        txt = work / f"p{idx:03d}.txt"
        mp3 = work / f"p{idx:03d}.mp3"
        zh = para["zh"].strip()
        min_dur = max(0.25, len(zh) / 11.0)
        ok = synthesize(zh, para["voice"], txt, mp3, min_dur)
        return idx, "ok" if ok else "FAILED"

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(synth, paras))
    bad = [idx for idx, status in results if status == "FAILED"]
    if bad:
        raise SystemExit(f"Synthesis FAILED for paragraphs: {bad}")
    print(f"Synthesized {len(results)} paragraphs in {time.time() - t0:.1f}s", flush=True)

    def proc_wav(para):
        idx = para["para"]
        err = mp3_to_normalized_wav(work / f"p{idx:03d}.mp3", work / f"p{idx:03d}.wav")
        return idx, err or "ok"

    with ThreadPoolExecutor(max_workers=4) as pool:
        wav_results = list(pool.map(proc_wav, paras))
    wav_bad = [(idx, err) for idx, err in wav_results if err != "ok"]
    if wav_bad:
        raise SystemExit(f"ffmpeg wav processing failed: {wav_bad[:5]}")

    for speaker in ("HOST", "GUEST"):
        sample = [
            work / f"p{para['para']:03d}.wav"
            for para in paras
            if speaker_bucket(para.get("speaker") or "") == speaker and len(para["zh"]) >= 40
        ][:8]
        vols = [mean_volume(path) for path in sample]
        avg = sum(vols) / max(1, len(vols))
        print(f"Voice loudness check {speaker} ({len(vols)} samples): mean={avg:.2f} dB", flush=True)

    silence = {
        "switch": write_silence(work / "sil_switch.wav", SWITCH_MS),
        "same": write_silence(work / "sil_same.wav", SAME_MS),
        "lead": write_silence(work / "sil_lead.wav", LEAD_MS),
        "tail": write_silence(work / "sil_tail.wav", TAIL_MS),
    }
    seq = [silence["lead"]]
    for i, para in enumerate(paras):
        if i > 0:
            changed = speaker_bucket(para.get("speaker") or "") != speaker_bucket(paras[i - 1].get("speaker") or "")
            seq.append(silence["switch"] if changed else silence["same"])
        seq.append(work / f"p{para['para']:03d}.wav")
    seq.append(silence["tail"])
    joined = work / "joined.wav"
    concat_wavs(work, seq, joined)
    encode_mp3(joined, final)
    verify_mp3(final)
    _ = duration_seconds(final)


if __name__ == "__main__":
    main()
