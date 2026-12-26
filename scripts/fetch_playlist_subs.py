#!/usr/bin/env python3
"""Download YouTube subtitles/transcripts for one video or a whole playlist.

Default fallback order per video:
  1. yt-dlp directly from YouTube (manual captions first, then auto-generated)
  2. TubeAlfred, if --tubealfred-cmd / TUBEALFRED_CMD or --tubealfred-url / TUBEALFRED_API_URL is set
  3. Public Invidious mirror API (--invidious / INVIDIOUS_BASE)
  4. youtube-transcript-api

Outputs (under --out, default: ./output/transcripts):
  raw/   original .vtt files
  txt/   cleaned plain-text transcripts with a header
  index.md, index.csv, playlist.jsonl
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lib.transcripts import (  # noqa: E402
    DEFAULT_METHODS,
    FetchConfig,
    classify_source,
    extract_playlist_id,
    extract_video_id,
    fetch_transcript,
    fmt_duration,
    has_cjk,
    list_playlist,
    log,
    parse_methods,
    probe_video,
    sanitize,
)
from lib.vtt import count_words, dedupe_lines, parse_cues, to_paragraphs  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument("--video", help="YouTube video URL or 11-character ID")
    src.add_argument("--playlist", help="YouTube playlist URL or ID")
    parser.add_argument("source", nargs="?", help="Video or playlist URL/ID (alternative to --video/--playlist)")
    parser.add_argument("--out", default="output/transcripts", help="output directory (default: ./output/transcripts)")
    parser.add_argument(
        "--methods",
        default=",".join(DEFAULT_METHODS),
        help="comma-separated fallback order (default: yt-dlp,tubealfred,invidious,youtube-transcript-api)",
    )
    parser.add_argument("--list-methods", action="store_true", help="print the resolved fallback order and exit")
    parser.add_argument("--cookies", help="Netscape cookies file passed through to yt-dlp")
    parser.add_argument("--cookies-from-browser", help="browser name for yt-dlp --cookies-from-browser, e.g. chrome")
    parser.add_argument("--invidious", default=None, help="preferred Invidious base URL (or set INVIDIOUS_BASE)")
    parser.add_argument("--tubealfred-cmd", default=None, help="command invoked as: CMD <video_id> (or TUBEALFRED_CMD)")
    parser.add_argument("--tubealfred-url", default=None, help="TubeAlfred REST base or URL template (or TUBEALFRED_API_URL)")
    parser.add_argument("--force", action="store_true", help="re-download even if a raw file already exists")
    parser.add_argument("--zip-name", default="", help="optional zip archive name written under --out")
    parser.add_argument("--delay", type=float, default=0.7, help="seconds to wait between videos")
    return parser.parse_args(argv)


def resolve_entries(args: argparse.Namespace, config: FetchConfig) -> tuple[str, list[dict]]:
    source = args.video or args.playlist or args.source
    if not source:
        raise SystemExit("Provide a video or playlist URL/ID via --video, --playlist, or a positional argument")
    if args.playlist:
        kind, ident = "playlist", extract_playlist_id(args.playlist) or args.playlist
    elif args.video:
        kind, ident = "video", extract_video_id(args.video) or args.video
    else:
        kind, ident = classify_source(source)

    if kind == "video":
        video_id = extract_video_id(ident) or ident
        info = probe_video(video_id, config)
        entry = {
            "id": video_id,
            "title": info.get("title") or video_id,
            "duration": info.get("duration"),
            "availability": info.get("availability"),
            "playlist_index": 1,
        }
        return f"https://www.youtube.com/watch?v={video_id}", [entry]

    playlist_url = ident if ident.startswith("http") else f"https://www.youtube.com/playlist?list={ident}"
    log("Listing playlist ...")
    entries = list_playlist(playlist_url, config)
    log(f"  {len(entries)} videos")
    return playlist_url, entries


def write_indexes(out: Path, rows: list[dict], source: str) -> None:
    cols = [
        "index", "title", "video_id", "url", "duration", "status", "sub_type", "language",
        "word_count", "txt_filename", "track_label", "method", "availability", "note",
    ]
    with open(out / "index.csv", "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    ok = [row for row in rows if row["status"] == "ok"]
    manual = [row for row in ok if row["sub_type"] == "manual"]
    auto = [row for row in ok if row["sub_type"] == "auto"]
    md = [
        "# YouTube transcripts",
        "",
        f"Source: {source}",
        "",
        f"- Videos: {len(rows)}",
        f"- Transcripts saved: {len(ok)} (manual captions: {len(manual)}, auto-generated: {len(auto)})",
        f"- No captions: {sum(row['status'] == 'no_captions' for row in rows)}",
        f"- Unavailable: {sum(row['status'] == 'unavailable' for row in rows)}",
        f"- Errors: {sum(row['status'] == 'error' for row in rows)}",
        f"- Total words: {sum(int(row['word_count'] or 0) for row in ok):,}",
        "",
        "| # | Title | Video ID | Duration | Status | Sub type | Language | Words | Transcript |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        title = row["title"].replace("|", "\\|")
        link = f"[{row['txt_filename']}]({urllib.parse.quote(row['txt_filename'])})" if row["txt_filename"] else ""
        md.append(
            f"| {row['index']} | [{title}]({row['url']}) | {row['video_id']} | {row['duration']} | "
            f"{row['status']} | {row['sub_type']} | {row['language']} | {row['word_count']} | {link} |"
        )
    notes = [row for row in rows if row["note"]]
    if notes:
        md += ["", "## Notes", ""]
        for row in notes:
            md.append(f"- #{row['index']} {row['title']} ({row['video_id']}): {row['note']}")
    (out / "index.md").write_text("\n".join(md) + "\n", encoding="utf-8")


def make_zip(out: Path, name: str) -> None:
    archive = out / name
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in ["index.md", "index.csv", "playlist.jsonl"]:
            if (out / fname).exists():
                zf.write(out / fname, fname)
        for sub in ["txt", "raw"]:
            folder = out / sub
            if folder.exists():
                for path in sorted(folder.glob("*")):
                    zf.write(path, f"{sub}/{path.name}")


def summarize(rows: list[dict]) -> None:
    ok = [row for row in rows if row["status"] == "ok"]
    log(
        f"Done: {len(rows)} videos, {len(ok)} ok "
        f"({sum(row['sub_type'] == 'manual' for row in ok)} manual, {sum(row['sub_type'] == 'auto' for row in ok)} auto), "
        f"{sum(row['status'] == 'no_captions' for row in rows)} no captions, "
        f"{sum(row['status'] == 'unavailable' for row in rows)} unavailable, "
        f"{sum(row['status'] == 'error' for row in rows)} errors"
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    methods = parse_methods(args.methods)
    if args.list_methods:
        print("Default fallback order: " + ",".join(DEFAULT_METHODS))
        print("Active fallback order:  " + ",".join(methods))
        return

    config = FetchConfig(
        methods=methods,
        cookies=args.cookies,
        cookies_from_browser=args.cookies_from_browser,
        invidious=args.invidious,
        tubealfred_cmd=args.tubealfred_cmd,
        tubealfred_url=args.tubealfred_url,
    )
    log("Fallback order: " + " -> ".join(methods))

    out = Path(args.out)
    raw_dir, txt_dir, tmpdir = out / "raw", out / "txt", out / ".tmp"
    for folder in (raw_dir, txt_dir, tmpdir):
        folder.mkdir(parents=True, exist_ok=True)

    source_label, entries = resolve_entries(args, config)
    (out / "playlist.jsonl").write_text(
        "\n".join(json.dumps(entry, ensure_ascii=False) for entry in entries) + "\n",
        encoding="utf-8",
    )

    rows = []
    prev_rows = {}
    if (out / "index.csv").exists():
        with open(out / "index.csv", encoding="utf-8-sig") as handle:
            for prev in csv.DictReader(handle):
                prev_rows[prev.get("video_id")] = prev

    for i, entry in enumerate(entries, 1):
        vid = entry.get("id")
        idx = entry.get("playlist_index") or i
        title = entry.get("title") or vid
        duration = entry.get("duration")
        avail = entry.get("availability")
        url = f"https://www.youtube.com/watch?v={vid}"
        base_name = f"{int(idx):02d} - {sanitize(title)} [{vid}]"
        row = {
            "index": idx, "title": title, "video_id": vid, "url": url,
            "duration": fmt_duration(duration), "duration_seconds": duration or "",
            "availability": avail or "public", "status": "", "sub_type": "",
            "language": "", "track_label": "", "word_count": "", "txt_filename": "",
            "raw_filename": "", "method": "", "note": "",
        }
        rows.append(row)
        log(f"[{idx}/{len(entries)}] {title} ({vid})")

        if title in ("[Private video]", "[Deleted video]") or avail in (
            "private", "needs_auth", "premium_only", "subscriber_only"
        ):
            row.update(status="unavailable", sub_type="none", note=f"video unavailable ({title if str(title).startswith('[') else avail})")
            continue

        tracks, chosen, method, errors = None, None, "", []
        existing = [] if args.force else sorted(raw_dir.glob(f"{int(idx):02d} - *[[]{vid}[]].*.vtt"))
        if existing:
            cached = existing[0]
            parts = cached.name[:-4].rsplit(".", 2)
            lang, kind = (parts[-2], parts[-1]) if len(parts) >= 3 else ("", "")
            prev = prev_rows.get(vid, {})
            label = prev.get("track_label") or f"{lang}{' (auto-generated)' if kind == 'auto' else ''}"
            chosen = {
                "label": label,
                "code": lang,
                "auto": kind == "auto",
                "vtt": cached.read_text(encoding="utf-8", errors="replace"),
            }
            method = prev.get("method") or "cached raw file"
            tracks = [chosen]

        if chosen is None:
            result, errors = fetch_transcript(vid, title, tmpdir, config)
            tracks, chosen, method = result.tracks, result.chosen, result.method

        row["method"] = method
        if chosen is None:
            if tracks:
                row.update(status="error", sub_type="error", note="caption list found but download failed; " + "; ".join(errors))
            elif tracks == []:
                row.update(status="no_captions", sub_type="none", note="no manual or auto captions available")
            else:
                row.update(status="error", sub_type="error", note="; ".join(errors) or "all methods failed")
            log("  ", row["status"], row["note"])
            continue

        kind = "auto" if chosen["auto"] else "manual"
        lang = chosen["code"] or "und"
        raw_name = f"{base_name}.{lang}.{kind}.vtt"
        if method != "cached raw file":
            for old in raw_dir.glob(f"{int(idx):02d} - *[[]{vid}[]].*.vtt"):
                old.unlink()
            (raw_dir / raw_name).write_text(chosen["vtt"], encoding="utf-8")
        else:
            raw_name = existing[0].name

        body = "\n\n".join(to_paragraphs(dedupe_lines(parse_cues(chosen["vtt"]))))
        wc = count_words(body)
        note = ""
        if has_cjk(title) and not lang.lower().startswith("zh"):
            note = "Chinese-language video, but the only caption track offered is English (translated captions)"
        header = [
            f"Title: {title}",
            f"URL: {url}",
            f"Video ID: {vid}",
            f"Playlist index: {idx}",
            f"Duration: {fmt_duration(duration)}",
            f"Subtitle type: {'auto-generated' if chosen['auto'] else 'manual (uploader-provided)'}",
            f"Language: {lang} ({chosen['label']})",
            f"Source: {method}",
            f"Word count: {wc}",
        ]
        if note:
            header.append(f"Note: {note}")
        txt_name = f"{base_name}.txt"
        for old in txt_dir.glob(f"{int(idx):02d} - *[[]{vid}[]].txt"):
            old.unlink()
        (txt_dir / txt_name).write_text("\n".join(header) + "\n" + "-" * 60 + "\n\n" + body + "\n", encoding="utf-8")
        row.update(
            status="ok", sub_type=kind, language=lang, track_label=chosen["label"],
            word_count=wc, txt_filename=f"txt/{txt_name}", raw_filename=f"raw/{raw_name}", note=note,
        )
        log(f"   ok: {kind} {lang} ({chosen['label']}), {wc} words, via {method}")
        time.sleep(max(0.0, args.delay))

    shutil.rmtree(tmpdir, ignore_errors=True)
    write_indexes(out, rows, source_label)
    if args.zip_name:
        make_zip(out, args.zip_name)
    summarize(rows)


if __name__ == "__main__":
    main()
