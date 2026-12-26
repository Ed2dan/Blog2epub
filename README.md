# Blog2epub

Tools for turning long-form essays and YouTube conversations into Chinese reading and listening editions:

1. Download YouTube transcripts
2. Translate podcasts and articles into Chinese
3. Dub the translations with Mandarin TTS

This repository currently ships the transcript → translate → dub pipeline.

## Setup

Python 3.10+ plus `ffmpeg` / `ffprobe`. `yt-dlp` is used as a CLI for YouTube access.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Debian/Ubuntu:
# sudo apt-get install ffmpeg
```

Copy the example secrets file and fill in the keys you have. Translation reads **environment variables first**, then `--env-file` / `API_KEYS_ENV` / `./api_keys.env` for any missing names.

```bash
cp api_keys.env.example api_keys.env
export GEMINI_API_KEY=...
export SILICONFLOW_API_KEY=...
export OPENROUTER_API_KEY=...
```

Never commit `api_keys.env`, `.env`, generated audio, or downloaded subtitles.

## 1. Download YouTube transcripts

Default fallback order:

1. **yt-dlp** directly from YouTube (manual captions first, then auto-generated)
2. **TubeAlfred**, only when you configure a command or URL hook
3. **Public Invidious** mirror API
4. **youtube-transcript-api**

TubeAlfred is an authenticated MCP/REST service. Configure it with a command or URL hook. If neither `--tubealfred-cmd` / `TUBEALFRED_CMD` nor `--tubealfred-url` / `TUBEALFRED_API_URL` is set, the downloader logs a skip and continues to Invidious.

```bash
# One video
python3 scripts/fetch_playlist_subs.py --video 'https://www.youtube.com/watch?v=VIDEO_ID'

# A playlist
python3 scripts/fetch_playlist_subs.py --playlist 'https://www.youtube.com/playlist?list=PLAYLIST_ID'

# Inspect or override the fallback order
python3 scripts/fetch_playlist_subs.py --list-methods
python3 scripts/fetch_playlist_subs.py --video VIDEO_ID --methods yt-dlp,invidious,youtube-transcript-api

# Cookies, TubeAlfred hook, Invidious override
python3 scripts/fetch_playlist_subs.py --video VIDEO_ID --cookies cookies.txt
python3 scripts/fetch_playlist_subs.py --video VIDEO_ID --cookies-from-browser chrome
python3 scripts/fetch_playlist_subs.py --video VIDEO_ID \
  --tubealfred-url 'https://your-tubealfred-base.example' \
  --invidious 'https://invidious.example'
```

If you have a TubeAlfred API key, set `TUBEALFRED_API_URL` to your TubeAlfred REST base and `TUBEALFRED_API_KEY`. A command hook should print VTT or TubeAlfred-style JSON on stdout:

```bash
export TUBEALFRED_CMD='python3 examples/tubealfred_hook.py'
```

Outputs go to `output/transcripts/` by default: `raw/*.vtt`, `txt/*.txt`, `index.md`, `index.csv`.

## 2. Translate into Chinese

Both translators use the same 3-tier fallback: **Gemini → SiliconFlow → OpenRouter free models**. They keep full-document context, pace requests, honour `Retry-After` / exponential backoff, redact keys in errors, and run head/tail completeness checks.

```bash
# Podcast dialogue from a VTT (or cleaned TXT)
python3 scripts/translate_podcast.py \
  --vtt output/transcripts/raw/01\ -\ Episode\ \[VIDEO_ID\].en.manual.vtt \
  --out-prefix output/podcasts/ep01 \
  --title 'Episode title' \
  --url 'https://www.youtube.com/watch?v=VIDEO_ID' \
  --host1-voice zh-CN-YunjianNeural \
  --host2-voice zh-CN-YunxiNeural

# Long-form article from HTML, source JSON, or plain text
python3 scripts/translate_article.py \
  --html data/article.html \
  --out-dir output/articles \
  --slug my-essay \
  --title 'Essay title' \
  --author 'Author Name' \
  --url 'https://example.com/essay'
```

Podcast translation writes `*-dialogue-turns.json`, `*-zh-dialogue.txt`, and `*-zh.html`. Article translation writes `<slug>-zh.json/.txt/.html` plus a completeness report.

## 3. Build dialogue turns and dub audio

`translate_podcast.py` already emits dialogue-turns JSON. Use `build_dialogue_turns.py` when you translated paragraph-by-paragraph and need speaker labels from the VTT `>>` markers.

```bash
python3 scripts/build_dialogue_turns.py \
  --vtt episode.en.manual.vtt \
  --en episode.txt \
  --zh episode-zh.txt \
  --out-json output/podcasts/ep01-dialogue-turns.json \
  --host-voice zh-CN-YunjianNeural \
  --guest-voice zh-CN-XiaoxiaoNeural
```

Single-voice podcast or article text (`zh-CN-YunjianNeural` by default):

```bash
python3 scripts/dub.py \
  --src output/podcasts/ep01-zh-dialogue.txt \
  --out output/podcasts/ep01-Yunjian.mp3 \
  --voice zh-CN-YunjianNeural
```

Two-voice dialogue (Yunjian + Xiaoxiao, or Yunjian + Yunxi):

```bash
python3 scripts/dub_dialogue.py \
  --turns-json output/podcasts/ep01-dialogue-turns.json \
  --out-mp3 output/podcasts/ep01-Yunjian-Xiaoxiao.mp3 \
  --host-voice zh-CN-YunjianNeural \
  --guest-voice zh-CN-XiaoxiaoNeural
```

Article dubbing from `<slug>-zh.json`:

```bash
python3 scripts/dub_article.py \
  --zh-json output/articles/my-essay-zh.json \
  --out-mp3 output/articles/my-essay-Yunjian.mp3 \
  --voice zh-CN-YunjianNeural \
  --source-label 'Palladium Magazine'
```

## Repository layout

```text
scripts/fetch_playlist_subs.py   YouTube transcript downloader
scripts/translate_podcast.py     Podcast translator
scripts/translate_article.py     Article translator
scripts/build_dialogue_turns.py  Dialogue-turns JSON builder
scripts/dub.py                   Single-voice dubbing
scripts/dub_dialogue.py          Dual-voice podcast dubbing
scripts/dub_article.py           Single-voice article dubbing
lib/                             Shared fallback, translation, and TTS helpers
tests/                           Offline unit tests
api_keys.env.example             Secret template (no real keys)
```

## Tests

```bash
python3 -m py_compile lib/*.py scripts/*.py
python3 scripts/fetch_playlist_subs.py --help
python3 -m unittest discover -s tests -v
```
