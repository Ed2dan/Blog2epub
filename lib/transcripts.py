"""YouTube transcript download with a 4-tier fallback chain.

Default order:
  1. yt-dlp (direct YouTube; manual captions, then auto-generated)
  2. TubeAlfred (pluggable CLI/HTTP hook; skipped when not configured)
  3. Public Invidious mirror API
  4. youtube-transcript-api
"""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from lib.vtt import snippets_to_vtt

DEFAULT_METHODS = ("yt-dlp", "tubealfred", "invidious", "youtube-transcript-api")
METHOD_ALIASES = {
    "ytdlp": "yt-dlp",
    "yt_dlp": "yt-dlp",
    "youtube-dl": "yt-dlp",
    "tube-alfred": "tubealfred",
    "tube_alfred": "tubealfred",
    "inv": "invidious",
    "yta": "youtube-transcript-api",
    "youtube_transcript_api": "youtube-transcript-api",
    "transcript-api": "youtube-transcript-api",
}
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
PLAYLIST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{13,}$")


def log(*args) -> None:
    print(*args, file=sys.stderr, flush=True)


def http_get(url: str, timeout: int = 40, headers: dict | None = None) -> tuple[int, str]:
    hdrs = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def sanitize(title: str, maxlen: int = 90) -> str:
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", title)
    text = re.sub(r"\s+", " ", text).strip().strip(".")
    if len(text) > maxlen:
        text = text[:maxlen].rstrip()
    return text or "untitled"


def fmt_duration(sec) -> str:
    if sec in (None, ""):
        return ""
    sec = int(sec)
    hours, rem = divmod(sec, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", text or ""))


def parse_methods(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_METHODS)
    methods = []
    for part in raw.split(","):
        name = part.strip().lower()
        if not name:
            continue
        name = METHOD_ALIASES.get(name, name)
        if name not in DEFAULT_METHODS:
            raise ValueError(
                f"Unknown transcript method {part!r}. "
                f"Use: {', '.join(DEFAULT_METHODS)}"
            )
        if name not in methods:
            methods.append(name)
    if not methods:
        raise ValueError("No transcript methods specified")
    return methods


def extract_video_id(value: str) -> str | None:
    value = (value or "").strip()
    if VIDEO_ID_RE.match(value):
        return value
    parsed = urllib.parse.urlparse(value)
    host = (parsed.netloc or "").lower()
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        return vid if VIDEO_ID_RE.match(vid) else None
    qs = urllib.parse.parse_qs(parsed.query)
    if qs.get("v"):
        vid = qs["v"][0]
        return vid if VIDEO_ID_RE.match(vid) else None
    parts = [p for p in parsed.path.split("/") if p]
    if parts and parts[0] in {"embed", "shorts", "live", "v"} and len(parts) > 1:
        vid = parts[1]
        return vid if VIDEO_ID_RE.match(vid) else None
    return None


def extract_playlist_id(value: str) -> str | None:
    value = (value or "").strip()
    parsed = urllib.parse.urlparse(value)
    qs = urllib.parse.parse_qs(parsed.query)
    if qs.get("list"):
        return qs["list"][0]
    if value.startswith("PL") or value.startswith("UU") or value.startswith("OL") or value.startswith("RD"):
        return value
    if PLAYLIST_ID_RE.match(value) and not VIDEO_ID_RE.match(value):
        return value
    return None


def classify_source(value: str) -> tuple[str, str]:
    """Return ('video'|'playlist', id_or_url)."""
    value = (value or "").strip()
    playlist_id = extract_playlist_id(value)
    video_id = extract_video_id(value)
    if playlist_id and (not video_id or "list=" in value or value == playlist_id):
        if "watch?v=" in value and "list=" in value:
            # A watch URL that also carries a playlist is treated as a playlist
            # only when the caller asked for playlist mode; default to the video.
            return "video", video_id or value
        return "playlist", playlist_id
    if video_id:
        return "video", video_id
    if playlist_id:
        return "playlist", playlist_id
    raise ValueError(f"Could not parse a YouTube video or playlist from {value!r}")


def lang_rank(code: str, label: str, title: str) -> int:
    code = (code or "").lower()
    label_l = (label or "").lower()
    if has_cjk(title):
        prefs = ["zh-hans", "zh-cn", "zh", "zh-hant", "zh-tw", "zh-hk"]
        if code in prefs:
            return prefs.index(code)
        if "chinese" in label_l or "中文" in label_l:
            return 1
        if code.startswith("zh"):
            return 5
        if code.startswith("en"):
            return 10
        return 20
    if code in ("en", "en-us", "en-gb", "en-orig"):
        return 0
    if code.startswith("en"):
        return 1
    if "english" in label_l:
        return 2
    return 10


def choose_track(tracks: list[dict], title: str) -> dict | None:
    if not tracks:
        return None

    def key(track):
        return (1 if track["auto"] else 0, lang_rank(track["code"], track["label"], title))

    return sorted(tracks, key=key)[0]


@dataclass
class FetchConfig:
    methods: list[str] = field(default_factory=lambda: list(DEFAULT_METHODS))
    cookies: str | None = None
    cookies_from_browser: str | None = None
    invidious: str | None = None
    tubealfred_cmd: str | None = None
    tubealfred_url: str | None = None
    tubealfred_api_key: str | None = None
    timeout: int = 180


@dataclass
class FetchResult:
    tracks: list[dict] | None
    chosen: dict | None
    method: str
    error: str = ""
    skipped: bool = False


class YtdlpBlocked(Exception):
    pass


def ytdlp_base_args(config: FetchConfig) -> list[str]:
    cmd = ["yt-dlp", "--no-warnings"]
    if config.cookies:
        cmd += ["--cookies", config.cookies]
    if config.cookies_from_browser:
        cmd += ["--cookies-from-browser", config.cookies_from_browser]
    return cmd


def list_playlist(url: str, config: FetchConfig | None = None) -> list[dict]:
    config = config or FetchConfig()
    cmd = ytdlp_base_args(config) + ["--flat-playlist", "--dump-json", url]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    entries = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            entries.append(json.loads(line))
    if not entries:
        raise RuntimeError("yt-dlp could not list the playlist:\n" + proc.stderr[-2000:])
    return entries


def probe_video(video_id: str, config: FetchConfig | None = None) -> dict:
    config = config or FetchConfig()
    url = f"https://www.youtube.com/watch?v={video_id}"
    cmd = ytdlp_base_args(config) + ["--skip-download", "--dump-json", url]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=config.timeout)
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            return json.loads(proc.stdout)
        except json.JSONDecodeError:
            pass
    return {"id": video_id, "title": video_id, "webpage_url": url}


def ytdlp_fetch(video_id: str, title: str, tmpdir: Path, config: FetchConfig) -> FetchResult:
    url = f"https://www.youtube.com/watch?v={video_id}"
    cmd = ytdlp_base_args(config) + ["--skip-download", "-J", url]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=config.timeout)
    stderr = proc.stderr or ""
    if "not a bot" in stderr or "Sign in to confirm" in stderr:
        raise YtdlpBlocked(stderr.strip().splitlines()[-1] if stderr.strip() else "bot check")
    if proc.returncode != 0 or not proc.stdout.strip():
        return FetchResult(None, None, "yt-dlp", stderr.strip()[-500:] or "yt-dlp failed")
    info = json.loads(proc.stdout)
    tracks = []
    for code in info.get("subtitles") or {}:
        if code != "live_chat":
            tracks.append({"label": code, "code": code, "auto": False})
    for code in info.get("automatic_captions") or {}:
        tracks.append({"label": code + " (auto-generated)", "code": code, "auto": True})
    chosen = choose_track(tracks, title)
    if not chosen:
        return FetchResult(tracks, None, "yt-dlp", "")
    for old in tmpdir.glob("*"):
        old.unlink()
    download = ytdlp_base_args(config) + [
        "--skip-download",
        "--write-auto-subs" if chosen["auto"] else "--write-subs",
        "--sub-langs",
        "^" + re.escape(chosen["code"]) + "$",
        "--sub-format",
        "vtt",
        "-o",
        str(tmpdir / "%(id)s.%(ext)s"),
        url,
    ]
    subprocess.run(download, capture_output=True, text=True, timeout=config.timeout)
    files = sorted(tmpdir.glob("*.vtt"))
    if not files:
        return FetchResult(tracks, None, "yt-dlp", "yt-dlp did not write a subtitle file")
    chosen = dict(chosen, vtt=files[0].read_text(encoding="utf-8", errors="replace"))
    return FetchResult(tracks, chosen, "yt-dlp")


def tubealfred_configured(config: FetchConfig) -> bool:
    cmd = (config.tubealfred_cmd or os.environ.get("TUBEALFRED_CMD") or "").strip()
    url = (config.tubealfred_url or os.environ.get("TUBEALFRED_API_URL") or "").strip()
    return bool(cmd or url)


def _tubealfred_headers(config: FetchConfig) -> dict[str, str]:
    key = (config.tubealfred_api_key or os.environ.get("TUBEALFRED_API_KEY") or "").strip()
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
        headers["X-API-Key"] = key
    return headers


def _tubealfred_request_url(base: str, video_id: str) -> str:
    base = base.strip()
    if "{video_id}" in base:
        return base.format(video_id=urllib.parse.quote(video_id))
    parsed = urllib.parse.urlparse(base)
    path = parsed.path.rstrip("/")
    if path.endswith("/transcript/fast") or "/transcript" in path:
        return base
    # User-supplied base URL: append the documented TubeAlfred transcript path.
    # This is only used when the operator configured TUBEALFRED_API_URL.
    joined = base.rstrip("/") + f"/v1/youtube/video/{urllib.parse.quote(video_id)}/transcript/fast"
    return joined


def parse_tubealfred_payload(payload, title: str) -> FetchResult:
    if isinstance(payload, str):
        text = payload.strip()
        if text.startswith("WEBVTT"):
            chosen = {"label": "tubealfred", "code": "und", "auto": False, "vtt": text}
            return FetchResult([chosen], chosen, "tubealfred")
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            if text:
                vtt = snippets_to_vtt([{"text": text, "start": 0, "duration": 0}])
                chosen = {"label": "tubealfred", "code": "und", "auto": False, "vtt": vtt}
                return FetchResult([chosen], chosen, "tubealfred")
            return FetchResult(None, None, "tubealfred", "empty TubeAlfred response")
    if not isinstance(payload, dict):
        return FetchResult(None, None, "tubealfred", "TubeAlfred response was not JSON or VTT")
    data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if payload.get("vtt"):
        chosen = {
            "label": payload.get("label") or "tubealfred",
            "code": payload.get("language_code") or payload.get("language") or "und",
            "auto": bool(payload.get("is_auto_generated") or payload.get("auto")),
            "vtt": payload["vtt"],
        }
        return FetchResult([chosen], chosen, "tubealfred")
    snippets = data.get("transcript") or data.get("snippets") or []
    tracks_meta = []
    for track in data.get("available_tracks") or []:
        kind = (track.get("kind") or "").lower()
        tracks_meta.append(
            {
                "label": track.get("language_name") or track.get("language_code") or "",
                "code": track.get("language_code") or "",
                "auto": kind == "auto" or bool(track.get("is_auto_generated")),
            }
        )
    if snippets:
        vtt = snippets_to_vtt(snippets)
        auto = bool(data.get("is_auto_generated"))
        code = data.get("language_code") or "und"
        label = data.get("language") or code
        if auto:
            label = f"{label} (auto-generated)"
        chosen = {"label": label, "code": code, "auto": auto, "vtt": vtt}
        return FetchResult(tracks_meta or [chosen], chosen, "tubealfred")
    plain = data.get("transcript_only_text") or data.get("text") or ""
    if plain:
        vtt = snippets_to_vtt([{"text": plain, "start": 0, "duration": 0}])
        chosen = {
            "label": data.get("language") or "tubealfred",
            "code": data.get("language_code") or "und",
            "auto": bool(data.get("is_auto_generated")),
            "vtt": vtt,
        }
        return FetchResult(tracks_meta or [chosen], chosen, "tubealfred")
    if tracks_meta:
        chosen = choose_track(tracks_meta, title)
        return FetchResult(tracks_meta, None, "tubealfred", "TubeAlfred listed tracks but returned no transcript")
    return FetchResult(None, None, "tubealfred", "TubeAlfred returned no transcript")


def tubealfred_fetch(video_id: str, title: str, config: FetchConfig) -> FetchResult:
    cmd = (config.tubealfred_cmd or os.environ.get("TUBEALFRED_CMD") or "").strip()
    url = (config.tubealfred_url or os.environ.get("TUBEALFRED_API_URL") or "").strip()
    if not cmd and not url:
        log(
            "  TubeAlfred is not configured "
            "(set --tubealfred-cmd / TUBEALFRED_CMD or --tubealfred-url / TUBEALFRED_API_URL); "
            "skipping to the next method"
        )
        return FetchResult(None, None, "tubealfred", "not configured", skipped=True)
    if cmd:
        argv = shlex.split(cmd) + [video_id]
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=config.timeout)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "TubeAlfred command failed").strip()[-400:]
            return FetchResult(None, None, "tubealfred", err)
        return parse_tubealfred_payload(proc.stdout, title)
    request_url = _tubealfred_request_url(url, video_id)
    try:
        status, body = http_get(request_url, timeout=40, headers=_tubealfred_headers(config))
    except Exception as exc:
        return FetchResult(None, None, "tubealfred", f"{type(exc).__name__}: {exc}")
    if status != 200:
        return FetchResult(None, None, "tubealfred", f"HTTP {status}: {body[:160]!r}")
    return parse_tubealfred_payload(body, title)


def yta_fetch(video_id: str, title: str) -> FetchResult:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return FetchResult(None, None, "youtube-transcript-api", "youtube-transcript-api not installed")
    api = YouTubeTranscriptApi()
    try:
        listing = api.list(video_id)
    except Exception as exc:
        return FetchResult(None, None, "youtube-transcript-api", type(exc).__name__)
    tracks = []
    objs = {}
    for track in listing:
        tracks.append(
            {
                "label": track.language + (" (auto-generated)" if track.is_generated else ""),
                "code": track.language_code,
                "auto": track.is_generated,
            }
        )
        objs[(track.language_code, track.is_generated)] = track
    chosen = choose_track(tracks, title)
    if not chosen:
        return FetchResult(tracks, None, "youtube-transcript-api")
    fetched = objs[(chosen["code"], chosen["auto"])].fetch()
    snippets = []
    for snip in fetched:
        snippets.append(
            {
                "text": snip.text,
                "start": snip.start,
                "duration": snip.duration or 0,
            }
        )
    return FetchResult(tracks, dict(chosen, vtt=snippets_to_vtt(snippets)), "youtube-transcript-api")


def discover_invidious(explicit: str | None = None) -> list[str]:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit.rstrip("/"))
    env_base = os.environ.get("INVIDIOUS_BASE", "").strip()
    if env_base:
        candidates.append(env_base.rstrip("/"))
    try:
        _, body = http_get("https://api.invidious.io/instances.json?sort_by=health", timeout=25)
        for _name, info in json.loads(body):
            if info.get("type") == "https" and info.get("api"):
                candidates.append(info["uri"].rstrip("/"))
    except Exception as exc:
        log("  (could not fetch Invidious instance list:", exc, ")")
    seen: list[str] = []
    for item in candidates:
        if item not in seen:
            seen.append(item)
    return seen


def invidious_captions(base: str, video_id: str) -> list[dict]:
    status, body = http_get(f"{base}/api/v1/captions/{video_id}", timeout=30)
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    data = json.loads(body)
    return data.get("captions", [])


def find_working_invidious(bases: list[str], probe_id: str) -> str | None:
    for base in bases:
        try:
            caps = invidious_captions(base, probe_id)
            if isinstance(caps, list):
                return base
        except Exception as exc:
            log(f"  invidious {base}: {type(exc).__name__} {exc}")
    return None


def invidious_fetch(base: str, video_id: str, title: str) -> FetchResult:
    caps = invidious_captions(base, video_id)
    tracks = []
    for cap in caps:
        label = cap.get("label", "")
        tracks.append(
            {
                "label": label,
                "code": cap.get("languageCode") or cap.get("language_code") or "",
                "auto": "auto-generated" in label.lower(),
                "url": cap.get("url"),
            }
        )
    chosen = choose_track(tracks, title)
    if not chosen:
        return FetchResult(tracks, None, f"invidious ({base})")
    path = chosen.get("url") or f"/api/v1/captions/{video_id}?label={urllib.parse.quote(chosen['label'])}"
    url = base + path if str(path).startswith("/") else path
    last = ""
    for attempt in range(3):
        try:
            status, body = http_get(url, timeout=60)
            if status == 200 and body.lstrip().startswith("WEBVTT"):
                return FetchResult(tracks, dict(chosen, vtt=body), f"invidious ({base})")
            last = f"HTTP {status}: {body[:120]!r}"
        except Exception as exc:
            last = f"{type(exc).__name__}: {exc}"
        time.sleep(2 + attempt * 3)
    return FetchResult(tracks, None, f"invidious ({base})", last)


ProviderFn = Callable[..., FetchResult]


def fetch_transcript(
    video_id: str,
    title: str,
    tmpdir: Path,
    config: FetchConfig,
    providers: dict[str, ProviderFn] | None = None,
    invidious_base: str | None = None,
) -> tuple[FetchResult, list[str]]:
    """Try methods in config.methods order. Returns (result, error notes)."""
    errors: list[str] = []
    last = FetchResult(None, None, "", "all methods failed")
    providers = providers or {}

    for method in config.methods:
        try:
            if method == "yt-dlp":
                fn = providers.get("yt-dlp")
                result = fn(video_id, title, tmpdir, config) if fn else ytdlp_fetch(video_id, title, tmpdir, config)
            elif method == "tubealfred":
                fn = providers.get("tubealfred")
                if fn:
                    result = fn(video_id, title, config)
                else:
                    result = tubealfred_fetch(video_id, title, config)
                if result.skipped:
                    continue
            elif method == "invidious":
                fn = providers.get("invidious")
                if fn:
                    result = fn(video_id, title, config)
                else:
                    bases = discover_invidious(config.invidious)
                    base = invidious_base or find_working_invidious(bases, video_id)
                    if not base:
                        result = FetchResult(None, None, "invidious", "no working Invidious instance")
                    else:
                        result = invidious_fetch(base, video_id, title)
            elif method == "youtube-transcript-api":
                fn = providers.get("youtube-transcript-api")
                result = fn(video_id, title) if fn else yta_fetch(video_id, title)
            else:
                errors.append(f"{method}: unknown method")
                continue
        except YtdlpBlocked as exc:
            errors.append("yt-dlp blocked: " + str(exc)[:120])
            last = FetchResult(None, None, "yt-dlp", str(exc))
            continue
        except Exception as exc:
            errors.append(f"{method}: {type(exc).__name__}: {exc}")
            last = FetchResult(None, None, method, str(exc))
            continue

        last = result
        if result.chosen:
            return result, errors
        if result.error:
            errors.append(f"{method}: {result.error}")
        elif result.tracks is not None:
            errors.append(f"{method}: caption list found but download failed")
        else:
            errors.append(f"{method}: no captions")
    return last, errors
