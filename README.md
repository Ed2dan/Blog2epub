# Blog2epub

把 **Palladium Magazine**（<https://www.palladiummag.com/>）和 **The Scholar's Stage**（<https://scholars-stage.org/>）的全部历史文章抓取下来，分别打包成干净的 EPUB 电子书。

电子书只保留文章正文：去掉网站导航、相关文章、订阅框、图片文件和 **读者评论**。目录按年份分组，书名和元数据里的年份范围、文章数量会在每次运行时自动计算。

## Quick start

需要 Python 3.10+。

```bash
pip install -r requirements.txt
python run.py
```

默认会依次处理两个站点：

1. 发现 / 拉取全部文章列表
2. 下载正文（Palladium 会缓存 HTML；Scholar's Stage 走 WordPress REST API 的 `content.rendered`，本身不含评论）
3. 生成 EPUB

第一次完整运行会比较久：Palladium 需要翻列表、分类和作者归档，并下载全部文章 HTML；之后再跑会复用缓存。Scholar's Stage 若遇到 HTTP 429，脚本会自动退避重试。

## Re-running（自动抓取新文章）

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

### Palladium Magazine

站点关闭了 WordPress REST API，sitemap 也不是完整的最新列表。每次运行都会重新合并：

- 首页分页列表
- 分类归档
- 作者归档
- XML sitemap

已下载过的文章 HTML 放在 `data/palladium/html_cache/`。除非加 `--force-refetch`，否则只下载新发现的文章。

### The Scholar's Stage

每次运行都会重新请求 WordPress REST API（大约 7–10 次分页 JSON），因此会自动包含新发表或已更新的文章。正文使用 `content.rendered`，不包含读者评论。

## Output locations

生成的电子书在：

- `output/Palladium-Magazine-Complete.epub`
- `output/The-Scholars-Stage-Complete.epub`

中间数据（不要提交到 git）：

- `data/palladium/articles.json`、`articles.csv`、`articles.md`、`verification.json`、`html_cache/`
- `data/scholars_stage/articles.json`、`posts.json`、`articles.csv`、`articles.md`、`verification.json`

`data/`、`output/` 和 `*.epub` 已写入 `.gitignore`。

## Repository layout

```text
run.py                 CLI 入口
requirements.txt
palladium/             Palladium 抓取与 EPUB 构建
scholars_stage/        Scholar's Stage 抓取与 EPUB 构建
common/                HTTP、EPUB 打包、校验
tests/                 语法 / 导入 / 路径检查
```
