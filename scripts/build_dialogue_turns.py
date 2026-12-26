#!/usr/bin/env python3
"""Build speaker-labeled dialogue-turns JSON from a podcast transcript.

Typical inputs:
  --vtt   raw YouTube captions with '>>' speaker-change markers
  --zh    Chinese translation (paragraphs, or the *-zh-dialogue.txt from translate_podcast.py)
  --en    optional cleaned English transcript used to align paragraphs

If --zh already contains speaker labels such as "[001] 主持人：...", those labels
are reused. Otherwise speakers are inferred from VTT '>>' turns and --first-speaker.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.vtt import dedupe_lines, parse_cues  # noqa: E402

LABEL_RE = re.compile(r"^\[(\d+)\]\s*(.+?)[：:]\s*(.*)$")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vtt", help="raw caption file with optional '>>' speaker markers")
    parser.add_argument("--en", help="cleaned English transcript")
    parser.add_argument("--zh", required=True, help="Chinese translation text")
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-txt", default="")
    parser.add_argument("--title", default="")
    parser.add_argument("--host-label", default="主持人")
    parser.add_argument("--guest-label", default="嘉宾")
    parser.add_argument("--host-voice", default="zh-CN-YunjianNeural")
    parser.add_argument("--guest-voice", default="zh-CN-XiaoxiaoNeural")
    parser.add_argument("--first-speaker", choices=["HOST", "GUEST"], default="HOST")
    return parser.parse_args(argv)


def vtt_speaker_turns(vtt_path: Path) -> list[str]:
    lines = dedupe_lines(parse_cues(vtt_path.read_text(encoding="utf-8")))
    turns: list[str] = []
    for _start, text in lines:
        parts = re.split(r">>+", text.replace("&gt;", ">"))
        for i, part in enumerate(parts):
            part = part.strip()
            if i > 0 or not turns:
                turns.append(part)
            elif part:
                turns[-1] = (turns[-1] + " " + part).strip()
    return [norm(turn) for turn in turns if norm(turn)]


def paragraphs_from_txt(path: Path) -> list[str]:
    raw = path.read_text(encoding="utf-8")
    if "----" in raw:
        raw = raw.split("----", 1)[1]
    labeled = []
    unlabeled = []
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        match = LABEL_RE.match(stripped)
        if match:
            labeled.append(match.group(3).strip() or stripped)
        else:
            unlabeled.append(stripped)
    if labeled and not unlabeled:
        return labeled
    paras = [norm(p) for p in re.split(r"\n\s*\n", raw) if norm(p)]
    return paras or unlabeled


def labeled_zh_lines(path: Path) -> list[tuple[str, str]] | None:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        match = LABEL_RE.match(line.strip())
        if match:
            rows.append((match.group(2).strip(), match.group(3).strip()))
    return rows or None


def speaker_for_index(index: int, first: str) -> str:
    even_host = first == "HOST"
    is_first = (index % 2 == 0) if even_host else (index % 2 == 1)
    return "HOST" if is_first else "GUEST"


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    voices = {"HOST": args.host_voice, "GUEST": args.guest_voice}
    labels = {"HOST": args.host_label, "GUEST": args.guest_label}

    labeled = labeled_zh_lines(Path(args.zh))
    paragraphs = []
    if labeled:
        host_names = {args.host_label, "HOST", "HOST1", "主持人"}
        for i, (label, zh) in enumerate(labeled, 1):
            speaker = "HOST" if label in host_names or label.startswith("主持") else "GUEST"
            paragraphs.append(
                {
                    "para": i,
                    "speaker": speaker,
                    "voice": voices[speaker],
                    "speaker_label": labels[speaker],
                    "en": "",
                    "zh": zh,
                }
            )
    else:
        zh_paras = paragraphs_from_txt(Path(args.zh))
        en_paras = paragraphs_from_txt(Path(args.en)) if args.en else []
        vtt_turns = vtt_speaker_turns(Path(args.vtt)) if args.vtt else []
        for i, zh in enumerate(zh_paras):
            if vtt_turns:
                speaker = speaker_for_index(min(i, len(vtt_turns) - 1), args.first_speaker)
            else:
                speaker = speaker_for_index(i, args.first_speaker)
            paragraphs.append(
                {
                    "para": i + 1,
                    "speaker": speaker,
                    "voice": voices[speaker],
                    "speaker_label": labels[speaker],
                    "en": en_paras[i] if i < len(en_paras) else "",
                    "zh": zh,
                }
            )

    groups = []
    for para in paragraphs:
        if groups and groups[-1]["speaker"] == para["speaker"]:
            groups[-1]["paragraphs"].append(para)
        else:
            groups.append({"speaker": para["speaker"], "voice": para["voice"], "paragraphs": [para]})
    for i, group in enumerate(groups, 1):
        group["turn"] = i

    data = {
        "episode": args.title,
        "voices": voices,
        "labels": labels,
        "paragraph_count": len(paragraphs),
        "turn_count": len(groups),
        "host_turns": sum(group["speaker"] == "HOST" for group in groups),
        "guest_turns": sum(group["speaker"] == "GUEST" for group in groups),
        "turns": [
            {"turn": group["turn"], "speaker": group["speaker"], "voice": group["voice"], "paragraphs": group["paragraphs"]}
            for group in groups
        ],
    }
    out_json = Path(args.out_json)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.out_txt:
        lines = []
        for group in groups:
            lines.append(f"[{group['turn']:03d}] {labels[group['speaker']]}")
            for para in group["paragraphs"]:
                lines.append(para["zh"])
            lines.append("")
        Path(args.out_txt).write_text("\n".join(lines), encoding="utf-8")

    print(
        f"paragraphs {len(paragraphs)} turns {len(groups)} "
        f"host {data['host_turns']} guest {data['guest_turns']}"
    )
    print(f"Saved {out_json}")


if __name__ == "__main__":
    main()
