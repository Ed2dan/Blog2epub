#!/usr/bin/env python3
"""Single-voice Mandarin dubbing for a translated podcast or article text file.

Default voice: zh-CN-YunjianNeural. Chunks long text, synthesizes with edge-tts,
concatenates with ffmpeg, and writes one MP3.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.dubbing import concat_wavs, encode_mp3, mp3_to_normalized_wav, synthesize, verify_mp3, write_silence  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--src", required=True, help="UTF-8 text or dialogue transcript to speak")
    parser.add_argument("--out", required=True, help="output MP3 path")
    parser.add_argument("--voice", default="zh-CN-YunjianNeural")
    parser.add_argument("--work-dir", default="", help="scratch directory (default: <out>.chunks)")
    parser.add_argument("--chunk-chars", type=int, default=1800)
    return parser.parse_args(argv)


def chunk_paragraphs(text: str, limit: int) -> list[str]:
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    chunks, cur = [], ""
    for para in paras:
        if cur and len(cur) + len(para) + 1 > limit:
            chunks.append(cur)
            cur = para
        else:
            cur = para if not cur else cur + "\n" + para
    if cur:
        chunks.append(cur)
    return chunks


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    src = Path(args.src)
    final = Path(args.out)
    final.parent.mkdir(parents=True, exist_ok=True)
    work = Path(args.work_dir) if args.work_dir else Path(str(final) + ".chunks")
    work.mkdir(parents=True, exist_ok=True)

    chunks = chunk_paragraphs(src.read_text(encoding="utf-8"), args.chunk_chars)
    print(f"{len(chunks)} chunks, chars={[len(c) for c in chunks]}", flush=True)

    wavs = []
    for i, chunk in enumerate(chunks):
        txt = work / f"{i:02d}.txt"
        mp3 = work / f"{i:02d}.mp3"
        wav = work / f"{i:02d}.wav"
        min_dur = max(0.25, len(chunk) / 11.0)
        if not synthesize(chunk, args.voice, txt, mp3, min_dur):
            raise SystemExit(f"chunk {i} FAILED")
        err = mp3_to_normalized_wav(mp3, wav)
        if err:
            raise SystemExit(f"ffmpeg failed on chunk {i}: {err}")
        print(f"chunk {i}: {len(chunk)} chars", flush=True)
        wavs.append(wav)

    lead = write_silence(work / "sil_lead.wav", 300)
    tail = write_silence(work / "sil_tail.wav", 800)
    gap = write_silence(work / "sil_gap.wav", 180)
    seq = [lead]
    for i, wav in enumerate(wavs):
        if i:
            seq.append(gap)
        seq.append(wav)
    seq.append(tail)
    joined = work / "joined.wav"
    concat_wavs(work, seq, joined)
    encode_mp3(joined, final)
    verify_mp3(final)


if __name__ == "__main__":
    main()
