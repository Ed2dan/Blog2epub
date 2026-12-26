#!/usr/bin/env python3
"""Single-voice Mandarin dubbing for a translated essay (<slug>-zh.json).

Default voice: zh-CN-YunjianNeural. Inserts pauses after the title, author intro,
and headings, then writes a loudness-normalized MP3.
"""
from __future__ import annotations

import argparse
import json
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

HEADING_MS = 700
PARA_MS = 300
LEAD_MS = 300
TAIL_MS = 800


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--zh-json", required=True, help="translated article JSON from translate_article.py")
    parser.add_argument("--out-mp3", required=True)
    parser.add_argument("--work-dir", default="")
    parser.add_argument("--voice", default="zh-CN-YunjianNeural")
    parser.add_argument("--author-zh", default="")
    parser.add_argument("--source-label", default="", help="spoken source credit, e.g. Palladium Magazine")
    parser.add_argument("--workers", type=int, default=3)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    data = json.loads(Path(args.zh_json).read_text(encoding="utf-8"))
    meta = data["meta"]
    work = Path(args.work_dir) if args.work_dir else Path(str(args.out_mp3) + ".chunks")
    work.mkdir(parents=True, exist_ok=True)
    final = Path(args.out_mp3)
    final.parent.mkdir(parents=True, exist_ok=True)

    author = args.author_zh or meta.get("author_zh") or meta.get("author") or ""
    source = args.source_label or meta.get("source") or ""
    intro = "作者：" + author + "。" if author else ""
    if source:
        intro += f"原载于 {source}。"
    segs = [{"kind": "title", "text": meta["title_zh"].rstrip("。") + "。"}]
    if intro:
        segs.append({"kind": "intro", "text": intro})
    for block in data["blocks"]:
        segs.append(
            {
                "kind": "heading" if str(block["tag"]).startswith("h") else "para",
                "text": block["zh"].strip(),
                "id": block["id"],
            }
        )
    for i, seg in enumerate(segs):
        seg["i"] = i

    def synth(seg):
        txt = work / f"s{seg['i']:03d}.txt"
        mp3 = work / f"s{seg['i']:03d}.mp3"
        min_dur = max(0.25, len(seg["text"]) / 12.0)
        ok = synthesize(seg["text"], args.voice, txt, mp3, min_dur)
        return seg["i"], "ok" if ok else "FAILED"

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        results = list(pool.map(synth, segs))
    bad = [idx for idx, status in results if status == "FAILED"]
    if bad:
        raise SystemExit(f"Synthesis FAILED: {bad}")
    print(f"Synthesized {len(segs)} segments in {time.time() - t0:.1f}s", flush=True)

    def to_wav(seg):
        err = mp3_to_normalized_wav(work / f"s{seg['i']:03d}.mp3", work / f"s{seg['i']:03d}.wav")
        return seg["i"], err

    with ThreadPoolExecutor(max_workers=4) as pool:
        wav_results = list(pool.map(to_wav, segs))
    wav_bad = [(idx, err) for idx, err in wav_results if err]
    if wav_bad:
        raise SystemExit(f"wav processing failed: {wav_bad[:3]}")

    sil = {ms: write_silence(work / f"sil_{ms}.wav", ms) for ms in (LEAD_MS, PARA_MS, HEADING_MS, TAIL_MS)}
    seq = [sil[LEAD_MS]]
    for i, seg in enumerate(segs):
        if i > 0:
            prev = segs[i - 1]
            gap = HEADING_MS if (prev["kind"] in ("title", "intro", "heading") or seg["kind"] == "heading") else PARA_MS
            seq.append(sil[gap])
        seq.append(work / f"s{seg['i']:03d}.wav")
    seq.append(sil[TAIL_MS])
    joined = work / "joined.wav"
    concat_wavs(work, seq, joined)
    encode_mp3(joined, final)
    verify_mp3(final)
    _ = duration_seconds(final)


if __name__ == "__main__":
    main()
