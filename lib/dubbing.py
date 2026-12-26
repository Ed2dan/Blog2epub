"""Shared edge-tts + ffmpeg helpers for article and podcast dubbing."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

SR = 24000
BITRATE = "64k"
TRIM_AF = (
    "silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.03,"
    "areverse,silenceremove=start_periods=1:start_threshold=-50dB:start_silence=0.06,areverse"
)


def edge_tts_cmd() -> list[str]:
    found = shutil.which("edge-tts")
    if found:
        return [found]
    return [sys.executable, "-m", "edge_tts"]


def duration_seconds(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True,
        text=True,
    )
    try:
        return float(proc.stdout.strip())
    except ValueError:
        return 0.0


def synthesize(text: str, voice: str, txt_path: Path, mp3_path: Path, min_dur: float, attempts: int = 8) -> bool:
    txt_path.write_text(text, encoding="utf-8")
    if (
        mp3_path.exists()
        and mp3_path.stat().st_size > 500
        and duration_seconds(mp3_path) >= min_dur
        and mp3_path.stat().st_mtime >= txt_path.stat().st_mtime - 1
    ):
        return True
    cmd = edge_tts_cmd()
    for attempt in range(attempts):
        mp3_path.unlink(missing_ok=True)
        proc = subprocess.run(
            cmd + ["-v", voice, "-f", str(txt_path), "--write-media", str(mp3_path)],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and mp3_path.exists() and mp3_path.stat().st_size > 500 and duration_seconds(mp3_path) >= min_dur:
            return True
        time.sleep(2 * (attempt + 1))
    return False


def mp3_to_normalized_wav(src: Path, wav: Path) -> str | None:
    proc = subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(src), "-ac", "1", "-ar", str(SR),
            "-af", TRIM_AF + ",loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "pcm_s16le", str(wav),
        ],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return proc.stderr[-300:]
    return None


def write_silence(path: Path, ms: int) -> Path:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"anullsrc=r={SR}:cl=mono",
            "-t", f"{ms / 1000:.3f}", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
    )
    return path


def concat_wavs(work: Path, files: list[Path], joined: Path) -> None:
    listing = work / "concat.txt"
    listing.write_text("".join(f"file '{item.name}'\n" for item in files), encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c:a", "pcm_s16le", str(joined)],
        check=True,
        cwd=str(work),
    )


def encode_mp3(joined: Path, final: Path) -> None:
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(joined),
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-ac", "1", "-ar", str(SR), "-c:a", "libmp3lame", "-b:a", BITRATE, str(final),
        ],
        check=True,
    )


def verify_mp3(final: Path) -> None:
    decode = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(final), "-f", "null", "-"],
        capture_output=True,
        text=True,
    )
    if decode.returncode != 0 or decode.stderr.strip():
        raise RuntimeError("Decode verification FAILED: " + decode.stderr)
    seconds = duration_seconds(final)
    size = final.stat().st_size
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60
    print(f"DONE {final}", flush=True)
    print(
        f"Size: {size} bytes ({size / 1024 / 1024:.2f} MB) | "
        f"Duration: {seconds:.2f}s ({hours:02d}:{minutes:02d}:{secs:05.2f}) | Decode: OK",
        flush=True,
    )
