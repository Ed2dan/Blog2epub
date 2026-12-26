"""Parse WebVTT captions into cleaned transcript paragraphs."""
from __future__ import annotations

import html
import re

TS_RE = re.compile(r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})\s*-->")
TAG_RE = re.compile(r"<[^>]+>")
SPEAKER_RE = re.compile(r"(?:^|\s)(?:>>+|»+)")


def parse_cues(vtt: str) -> list[tuple[float, list[str]]]:
    cues: list[tuple[float, list[str]]] = []
    blocks = re.split(r"\n\s*\n", vtt.replace("\r\n", "\n").replace("\r", "\n"))
    for block in blocks:
        lines = block.split("\n")
        idx = next((i for i, line in enumerate(lines) if "-->" in line), None)
        if idx is None:
            continue
        match = TS_RE.search(lines[idx])
        start = 0.0
        if match:
            hours = int(match.group(1) or 0)
            start = hours * 3600 + int(match.group(2)) * 60 + int(match.group(3)) + int(match.group(4)) / 1000
        text_lines = []
        for line in lines[idx + 1 :]:
            line = TAG_RE.sub("", line)
            line = html.unescape(line)
            line = line.replace("\u200b", "").replace("\xa0", " ")
            line = re.sub(r"\s+", " ", line).strip()
            if line:
                text_lines.append(line)
        if text_lines:
            cues.append((start, text_lines))
    return cues


def dedupe_lines(cues: list[tuple[float, list[str]]]) -> list[list]:
    """Remove YouTube rolling-caption duplicates."""
    out: list[list] = []
    recent: list[str] = []
    for start, lines in cues:
        for line in lines:
            if line in recent[-3:]:
                continue
            if out and out[-1][1] == line:
                continue
            out.append([start, line])
            recent.append(line)
    return out


def to_paragraphs(lines: list[list], gap: float = 30.0, max_chars: int = 700) -> list[str]:
    """Join caption lines into paragraphs; start a new paragraph at each speaker change (>>)."""
    turns: list[list] = []
    cur_turn: list = []
    for start, text in lines:
        pieces = SPEAKER_RE.split(text)
        lead = SPEAKER_RE.match(text) is not None
        for j, piece in enumerate(pieces):
            piece = piece.strip()
            if j > 0 or (lead and j == 0):
                if cur_turn:
                    turns.append(cur_turn)
                cur_turn = []
            if piece:
                cur_turn.append([start, piece])
    if cur_turn:
        turns.append(cur_turn)

    paras: list[str] = []
    for turn in turns:
        cur: list[str] = []
        cur_start = None
        cur_len = 0
        for start, text in turn:
            if cur and (
                (start - cur_start >= gap and re.search(r"[.!?。！？\"”]$", cur[-1]))
                or cur_len >= max_chars * 2
            ):
                paras.append(" ".join(cur))
                cur, cur_start, cur_len = [], None, 0
            if cur_start is None:
                cur_start = start
            cur.append(text)
            cur_len += len(text) + 1
            if cur_len >= max_chars and re.search(r"[.!?。！？\"”]$", text):
                paras.append(" ".join(cur))
                cur, cur_start, cur_len = [], None, 0
        if cur:
            paras.append(" ".join(cur))
    return paras


def count_words(text: str) -> int:
    cjk = len(re.findall(r"[\u3400-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", text))
    return cjk + latin


def snippets_to_vtt(snippets: list[dict]) -> str:
    """Build a WEBVTT document from {text, start, duration} or TubeAlfred-style segments."""
    lines = ["WEBVTT", ""]

    def ts(seconds: float) -> str:
        ms = int(round(float(seconds) * 1000))
        hours, ms = divmod(ms, 3600000)
        minutes, ms = divmod(ms, 60000)
        secs, ms = divmod(ms, 1000)
        return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"

    for snip in snippets:
        if "start_ms" in snip:
            start = float(snip.get("start_ms") or 0) / 1000.0
            end = float(snip.get("end_ms") or snip.get("start_ms") or 0) / 1000.0
        else:
            start = float(snip.get("start") or 0)
            duration = snip.get("duration")
            end = start + float(duration or 0)
        text = str(snip.get("text") or "").strip()
        if not text:
            continue
        lines += [f"{ts(start)} --> {ts(end)}", text, ""]
    return "\n".join(lines)


def vtt_to_text(vtt: str) -> str:
    return "\n\n".join(to_paragraphs(dedupe_lines(parse_cues(vtt))))
