# Blog2epub

本仓库包含两套工具：

1. **博客归档 EPUB**：抓取 Palladium Magazine 与 The Scholar's Stage 的全部历史文章，打包成干净电子书（只保留正文，不含读者评论）。
2. **YouTube 字幕 / 翻译 / 配音**：下载字幕，把播客和文章译成中文，再用普通话 TTS 配音。

需要 Python 3.10+。YouTube / 配音流程还需要 `ffmpeg` / `ffprobe`，以及作为 CLI 使用的 `yt-dlp`。

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Debian/Ubuntu（配音需要）:
# sudo apt-get install ffmpeg
```

翻译与配音会先读环境变量，再读 `--env-file` / `API_KEYS_ENV` / `./api_keys.env` 里缺失的项：

```bash
cp api_keys.env.example api_keys.env
export GEMINI_API_KEY=...
export SILICONFLOW_API_KEY=...
export OPENROUTER_API_KEY=...
```

不要提交 `api_keys.env`、`.env`、生成的音频、下载的字幕、抓取缓存或 `.epub` 文件。

---

## 博客归档 EPUB

把 **Palladium Magazine**（<https://www.palladiummag.com/>）和 **The Scholar's Stage**（<https://scholars-stage.org/>）的全部历史文章抓取下来，分别打包成干净的 EPUB 电子书。

电子书只保留文章正文：去掉网站导航、相关文章、订阅框、图片文件和 **读者评论**。目录按年份分组，书名和元数据里的年份范围、文章数量会在每次运行时自动计算。

### Quick start

```bash
pip install -r requirements.txt
python run.py
```

默认会依次处理两个站点：

1. 发现 / 拉取全部文章列表
2. 下载正文（Palladium 会缓存 HTML；Scholar's Stage 走 WordPress REST API 的 `content.rendered`，本身不含评论）
3. 生成 EPUB

第一次完整运行会比较久：Palladium 需要翻列表、分类和作者归档，并下载全部文章 HTML；之后再跑会复用缓存。Scholar's Stage 若遇到 HTTP 429，脚本会自动退避重试。

### Re-running（自动抓取新文章）

以后直接再跑一次即可。脚本会重新发现文章列表，把新发表的文章补进去，并重建 EPUB。

```bash
python run.py
python run.py --site palladium
python run.py --site scholars-stage
python run.py --force-refetch
python run.py --validate
```

| 命令 | 作用 |
| --- | --- |
| `python run.py` | 处理两个站点；Palladium 复用已缓存 HTML，只下载新文章 |
| `python run.py --site palladium` | 只更新 Palladium Magazine |
| `python run.py --site scholars-stage` | 只更新 The Scholar's Stage |
| `python run.py --force-refetch` | 强制重新下载 Palladium 的全部 HTML 缓存 |
| `python run.py --validate` | 生成后检查 EPUB 的 ZIP / OPF / NCX / NAV / XHTML 结构 |
| `python run.py --validate-only` | 不抓取，只检查 `output/` 里已有的 EPUB |

其他常用参数：

- `--data-dir`：JSON / CSV / HTML 缓存目录，默认 `./data`
- `--output-dir`：EPUB 输出目录，默认 `./output`
- `--delay`：请求间隔秒数，默认 `0.3`
- `--link-check`：仅 Palladium，额外抓取每篇文章页面做站内链接核对（更慢）

#### Palladium Magazine

站点关闭了 WordPress REST API，sitemap 也不是完整的最新列表。每次运行都会重新合并：

- 首页分页列表
- 分类归档
- 作者归档
- XML sitemap

已下载过的文章 HTML 放在 `data/palladium/html_cache/`。除非加 `--force-refetch`，否则只下载新发现的文章。

#### The Scholar's Stage

每次运行都会重新请求 WordPress REST API（大约 7–10 次分页 JSON），因此会自动包含新发表或已更新的文章。正文使用 `content.rendered`，不包含读者评论。

#### Output locations

生成的电子书在：

- `output/Palladium-Magazine-Complete.epub`
- `output/The-Scholars-Stage-Complete.epub`

中间数据（不要提交到 git）：

- `data/palladium/articles.json`、`articles.csv`、`articles.md`、`verification.json`、`html_cache/`
- `data/scholars_stage/articles.json`、`posts.json`、`articles.csv`、`articles.md`、`verification.json`

---

## YouTube transcripts, translation, and dubbing

Tools for turning long-form essays and YouTube conversations into Chinese reading and listening editions:

1. Download YouTube transcripts
2. Translate podcasts and articles into Chinese
3. Dub the translations with Mandarin TTS

### 1. Download YouTube transcripts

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

### 2. Translate into Chinese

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

### 3. Build dialogue turns and dub audio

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

---

## Repository layout

```text
run.py                           EPUB CLI 入口
palladium/                       Palladium 抓取与 EPUB 构建
scholars_stage/                  Scholar's Stage 抓取与 EPUB 构建
common/                          EPUB HTTP、打包、校验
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
requirements.txt
```

## Tests

```bash
python3 tests/test_smoke.py
python3 -m py_compile run.py common/*.py palladium/*.py scholars_stage/*.py lib/*.py scripts/*.py
python3 run.py --help
python3 scripts/fetch_playlist_subs.py --help
python3 -m unittest discover -s tests -v
```
