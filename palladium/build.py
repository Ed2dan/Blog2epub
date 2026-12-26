#!/usr/bin/env python3
"""Download Palladium article HTML (with cache) and build a clean EPUB."""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections import Counter
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from common.epub import book_title, fmt_date, stable_uuid, utc_modified, write_epub, year_span
from common.http import HttpClient

CAT = {
    "articles": "Articles",
    "podcasts": "Podcasts",
    "salons": "Salons",
    "print-editions": "Print Editions",
    "film": "Film",
    "uncategorized": "Uncategorized",
}

ALLOWED = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "li", "em", "i",
    "strong", "b", "a", "br", "hr", "sub", "sup", "table", "thead", "tbody", "tfoot",
    "tr", "td", "th", "caption", "figure", "figcaption", "dl", "dt", "dd", "div", "span",
    "pre", "code", "section",
}
BLOCK = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "li", "table",
    "figure", "figcaption", "dl", "dt", "dd", "div", "hr", "pre", "section",
}
PROMO_LINK = re.compile(r"buy\.stripe\.com|palladiummag\.com/subscribe", re.I)
DROP_SELECTORS = [
    ".author-bio", ".jp-relatedposts", ".patron-row", ".paywall-jump", ".mceTemp",
    "script", "style", "noscript", "form", "svg", "#comments", ".comments-area",
    "#respond", ".sharedaddy", ".jp-sharing-input-touch", ".addtoany_share_save_container",
    ".sd-sharing-enabled", ".newsletter", ".subscribe-form", ".related-posts",
    ".post-navigation", ".comment-respond", "#comments", ".comments",
]

XHTML_HEAD = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head>
<meta charset="utf-8"/>
<title>{title}</title>
<link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
"""

CSS = """@charset "utf-8";
body { font-family: "Palatino Linotype", Palatino, "Book Antiqua", Georgia, "Times New Roman", serif; line-height: 1.55; margin: 0 4%; text-align: left; hyphens: auto; }
p { margin: 0 0 0.2em 0; text-indent: 1.3em; orphans: 2; widows: 2; }
.article-body > p:first-child, h1 + p, h2 + p, h3 + p, h4 + p, h5 + p, h6 + p, blockquote p, li p, figure + p, hr + p, table + p { text-indent: 0; }
.article-body > p:first-child { margin-top: 0.4em; }
p.center { text-align: center; text-indent: 0; }
h1, h2, h3, h4, h5, h6 { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; line-height: 1.25; text-align: left; page-break-after: avoid; }
h2, h3 { font-size: 1.25em; margin: 1.6em 0 0.6em 0; }
h4 { font-size: 1.1em; margin: 1.4em 0 0.5em 0; }
h5, h6 { font-size: 1em; margin: 1.2em 0 0.4em 0; }
a { color: inherit; text-decoration: underline; }
header.article-header { margin: 0 0 1.6em 0; padding-bottom: 0.8em; border-bottom: 1px solid #999; }
p.kicker { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 0.75em; letter-spacing: 0.15em; text-transform: uppercase; color: #666; text-indent: 0; margin: 0 0 0.6em 0; }
h1.article-title { font-size: 1.7em; margin: 0 0 0.6em 0; font-weight: bold; }
p.article-meta { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 0.9em; text-indent: 0; margin: 0 0 0.3em 0; }
p.article-meta .byline { font-weight: bold; }
p.article-url { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 0.75em; color: #666; text-indent: 0; margin: 0; word-wrap: break-word; }
p.featured-caption { font-size: 0.8em; font-style: italic; color: #666; text-indent: 0; margin: 0 0 1.2em 0; }
blockquote { margin: 1em 1.5em 1em 2em; padding-left: 0.8em; border-left: 3px solid #bbb; font-style: italic; }
blockquote p { text-indent: 0; margin-bottom: 0.4em; }
ul, ol { margin: 0.6em 0 0.8em 0; padding-left: 1.6em; }
li { margin: 0.25em 0; }
figure.caption { margin: 1em 1.5em; text-align: center; }
figcaption { font-size: 0.85em; font-style: italic; color: #555; text-align: center; }
p.embed-link { text-indent: 0; margin: 1em 0; padding: 0.4em 0.8em; border: 1px solid #ccc; font-size: 0.9em; }
span.math { font-style: normal; }
table { border-collapse: collapse; margin: 1em auto; font-size: 0.9em; }
td, th { border: 1px solid #aaa; padding: 0.3em 0.6em; vertical-align: top; }
td p, th p, td div, th div { text-indent: 0; margin: 0; }
hr { border: 0; border-top: 1px solid #999; width: 30%; margin: 1.5em auto; }
section.author-bio { margin-top: 2em; padding-top: 0.6em; border-top: 1px solid #999; font-size: 0.9em; }
h3.bio-heading { font-size: 0.85em; letter-spacing: 0.1em; text-transform: uppercase; color: #666; margin: 0 0 0.4em 0; }
section.author-bio p { text-indent: 0; }
dl { margin: 0.8em 0; }
dt, dd { margin: 0.2em 0; }
section.titlepage { text-align: center; margin-top: 12%; }
section.titlepage p { text-indent: 0; text-align: center; }
p.tp-kicker { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; letter-spacing: 0.25em; text-transform: uppercase; font-size: 0.9em; color: #666; }
h1.tp-title { font-size: 2.2em; text-align: center; margin: 0.6em 0 0.2em 0; }
p.tp-range { font-size: 1.4em; margin: 0.2em 0 1em 0; }
hr.tp-rule { width: 20%; }
p.tp-summary { font-size: 1.05em; margin: 1em 0; }
table.tp-table { margin: 1em auto; border-collapse: collapse; font-size: 0.9em; }
table.tp-table td { border: none; padding: 0.15em 0.8em; }
p.tp-cats { font-size: 0.85em; color: #555; margin-top: 1em; }
p.tp-note { font-size: 0.8em; color: #666; margin: 2em 8% 0 8%; }
p.tp-src { font-size: 0.85em; margin-top: 1.5em; }
"""


def esc(text: str) -> str:
    return html.escape(text, quote=True)


def is_promo(el) -> bool:
    if el.name not in ("p", "div", "h6"):
        return False
    text = el.get_text(" ", strip=True)
    if len(text) > 320:
        return False
    if any(PROMO_LINK.search(a.get("href") or "") for a in el.find_all("a")):
        return True
    if el.name == "h6" and text.startswith("*All members also receive"):
        return True
    return False


def embed_link(iframe, base: str) -> tuple[str, str]:
    src = (iframe.get("src") or "").strip()
    title = (iframe.get("title") or "").strip()
    host = src.split("/")[2] if "//" in src else ""
    if "youtube" in host:
        match = re.search(r"/embed/([\w-]+)", src)
        url = f"https://www.youtube.com/watch?v={match.group(1)}" if match else src
        label = "Watch the video on YouTube"
    elif "podbean" in host:
        url = base
        label = "Listen to the podcast episode (audio player on the original page)"
    elif "spotify" in host:
        url = src.replace("/embed-podcast/", "/").replace("/embed/", "/")
        label = "Listen on Spotify"
    elif "vimeo" in host:
        match = re.search(r"/video/(\d+)", src)
        url = f"https://vimeo.com/{match.group(1)}" if match else src
        label = "Watch the video on Vimeo"
    else:
        url = src or base
        label = "Open embedded media"
    if title and "podbean" not in host:
        label += f": {title}"
    return url, label


def math_text(node) -> str:
    def conv(item):
        if isinstance(item, NavigableString):
            return str(item)
        kids = [conv(c) for c in item.children if not (isinstance(c, NavigableString) and not str(c).strip())]
        if item.name == "mfrac" and len(kids) >= 2:
            return f"({kids[0].strip()}) / ({kids[1].strip()})"
        return " ".join(k for k in kids if k.strip())

    return re.sub(r"\s+", " ", conv(node)).strip()


def clean_text_nodes(root) -> None:
    for string in list(root.find_all(string=True)):
        if isinstance(string, Comment):
            string.extract()
            continue
        value = str(string)
        value = "".join(ch for ch in value if ch in "\t\n\r" or ord(ch) >= 0x20)
        value = value.replace("\u00ad", "")
        if value != str(string):
            string.replace_with(value)


def cache_path(cache_dir: str, post_id: int) -> str:
    return os.path.join(cache_dir, f"{post_id}.html")


def download_html(
    articles: list[dict],
    cache_dir: str,
    force_refetch: bool = False,
    delay: float = 0.3,
) -> dict:
    os.makedirs(cache_dir, exist_ok=True)
    client = HttpClient(delay=delay)
    downloaded = 0
    reused = 0
    failed = []
    for article in articles:
        path = cache_path(cache_dir, article["post_id"])
        if not force_refetch and os.path.isfile(path) and os.path.getsize(path) > 0:
            reused += 1
            continue
        response = client.get(article["url"])
        if response.status_code != 200 or not response.text.strip():
            failed.append({"post_id": article["post_id"], "url": article["url"], "status": response.status_code})
            continue
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(response.text)
        downloaded += 1
        if downloaded % 25 == 0:
            print(f"  downloaded {downloaded} new HTML files...", file=sys.stderr)
    summary = {
        "downloaded": downloaded,
        "reused": reused,
        "failed": failed,
        "http_requests": client.requests_made,
    }
    print(
        f"HTML cache: reused {reused}, downloaded {downloaded}, failed {len(failed)}",
        file=sys.stderr,
    )
    if failed:
        raise RuntimeError(f"failed to download {len(failed)} Palladium article(s): {failed[:5]}")
    return summary


def extract(article: dict, cache_dir: str, stats: dict):
    path = cache_path(cache_dir, article["post_id"])
    with open(path, encoding="utf-8") as handle:
        raw = handle.read()
    soup = BeautifulSoup(raw, "lxml")
    article_el = soup.find("article")
    if article_el is None:
        raise RuntimeError(f"no <article> in cached HTML for post {article['post_id']}")
    content = article_el.find(class_="entry-content")
    if content is None:
        raise RuntimeError(f"no .entry-content in cached HTML for post {article['post_id']}")
    base = article["url"]
    bios = []
    for bio in content.select(".author-bio"):
        text = bio.get_text(" ", strip=True)
        if text:
            bios.append(bio)
    bio_html = []
    for bio in bios:
        frag = BeautifulSoup(str(bio), "lxml")
        bio_html.append(frag.find(class_="author-bio"))
    for selector in DROP_SELECTORS:
        for node in content.select(selector):
            node.decompose()
    for iframe in list(content.find_all("iframe")):
        url, label = embed_link(iframe, base)
        paragraph = soup.new_tag("p")
        paragraph["class"] = "embed-link"
        em = soup.new_tag("em")
        anchor = soup.new_tag("a", href=url)
        anchor.string = label
        em.append(anchor)
        paragraph.append(em)
        holder = iframe
        while (
            holder.parent is not None
            and holder.parent is not content
            and holder.parent.name in ("div", "figure", "span")
            and not holder.parent.get_text(strip=True)
            and len(holder.parent.find_all("iframe")) == 1
        ):
            holder = holder.parent
        if holder.parent is not None and holder.parent.name == "p" and not holder.parent.get_text(strip=True):
            holder.parent.replace_with(paragraph)
        elif holder.parent is not None and holder.parent.name == "p":
            parent = holder.parent
            holder.extract()
            parent.insert_after(paragraph)
        else:
            holder.replace_with(paragraph)
        stats["embeds"] += 1
    for node in list(content.find_all(["p", "div", "h6"])):
        if node.parent is not None and is_promo(node):
            stats["promo_removed"] += 1
            node.decompose()
    for node in list(content.find_all(["video", "audio", "embed", "object"])):
        node.decompose()
    for math in list(content.find_all("math")):
        span = soup.new_tag("span")
        span["class"] = "math"
        span.string = math_text(math)
        math.replace_with(span)
    for figure in list(content.find_all("figure")):
        if figure.parent is None:
            continue
        caption = figure.find("figcaption")
        captext = caption.get_text(" ", strip=True) if caption else ""
        if not captext:
            alts = [im.get("alt", "").strip() for im in figure.find_all("img") if im.get("alt", "").strip()]
            captext = "; ".join(alts)
        for im in figure.find_all(["img", "picture", "source"]):
            im.decompose()
        if captext:
            if caption is None:
                caption = soup.new_tag("figcaption")
                figure.append(caption)
            stats["captions"] += 1
        elif not figure.get_text(strip=True):
            figure.decompose()
    for im in list(content.find_all(["img", "picture", "source"])):
        alt = (im.get("alt") or "").strip()
        stats["imgs_dropped"] += 1
        if alt:
            span = soup.new_tag("span")
            span["class"] = "img-alt"
            span.string = f"[{alt}]"
            im.replace_with(span)
        else:
            im.decompose()
    for wbr in list(content.find_all("wbr")):
        wbr.decompose()
    clean_text_nodes(content)
    return content, bio_html


def serialize(node, base: str, ids: dict) -> str:
    out = []

    def rec(item):
        if isinstance(item, Comment):
            return
        if isinstance(item, NavigableString):
            out.append(esc(str(item)))
            return
        if not isinstance(item, Tag):
            return
        name = item.name.lower()
        if name in ("script", "style", "iframe", "img", "noscript"):
            return
        if name not in ALLOWED:
            for child in item.children:
                rec(child)
            return
        attrs = ""
        if name == "a":
            href = (item.get("href") or "").strip()
            if href and not href.lower().startswith(("javascript:", "mailto:#")):
                if not href.startswith("#"):
                    href = urljoin(base, href)
                attrs += f' href="{esc(href)}"'
            for key in ("id", "name"):
                value = item.get(key)
                if value:
                    value = re.sub(r"[^\w\-.:]", "_", value)
                    if not re.match(r"[A-Za-z_]", value):
                        value = "id_" + value
                    if value in ids:
                        ids[value] += 1
                        value = f"{value}_{ids[value]}"
                    else:
                        ids[value] = 1
                    attrs += f' id="{esc(value)}"'
                    break
        elif name in ("td", "th"):
            for key in ("colspan", "rowspan"):
                if item.get(key) and str(item.get(key)).isdigit():
                    attrs += f' {key}="{item.get(key)}"'
        elif name == "ol":
            if item.get("start") and str(item.get("start")).lstrip("-").isdigit():
                attrs += f' start="{item.get("start")}"'
        classes = item.get("class") or []
        cls = classes if isinstance(classes, str) else " ".join(classes)
        if name == "p" and "embed-link" in cls:
            attrs += ' class="embed-link"'
        if name == "p" and "text-align: center" in (item.get("style") or ""):
            attrs += ' class="center"'
        if name == "span" and "math" in cls:
            attrs += ' class="math"'
        if name == "figure":
            attrs += ' class="caption"'
        if name in ("br", "hr"):
            out.append(f"<{name}{attrs}/>")
            return
        start = len(out)
        out.append(f"<{name}{attrs}>")
        for child in item.children:
            rec(child)
        inner = "".join(out[start + 1:])
        if name in BLOCK and not inner.strip() and name not in ("hr",):
            del out[start:]
            return
        if name == "a" and "href=" not in attrs and "id=" not in attrs:
            del out[start]
            out.append(f"</{name}>")
            del out[-1]
            return
        out.append(f"</{name}>")

    for child in node.children:
        rec(child)
    return "".join(out)


def category_label(raw: str) -> str:
    first = (raw or "").split(",")[0].strip()
    if first in CAT:
        return CAT[first]
    if first:
        return first.replace("-", " ").title()
    return "Uncategorized"


def build_epub(data_dir: str, output_path: str, cache_dir: str | None = None) -> str:
    cache_dir = cache_dir or os.path.join(data_dir, "html_cache")
    articles_path = os.path.join(data_dir, "articles.json")
    with open(articles_path, encoding="utf-8") as handle:
        articles = json.load(handle)
    articles.sort(key=lambda item: item["index"])
    if not articles:
        raise RuntimeError("no Palladium articles to package")

    stats = {"promo_removed": 0, "embeds": 0, "captions": 0, "imgs_dropped": 0, "bios": 0}
    chapters = []
    empty = []
    for article in articles:
        content, bios = extract(article, cache_dir, stats)
        ids = {}
        body = serialize(content, article["url"], ids)
        words = len(BeautifulSoup(body, "lxml").get_text(" ", strip=True).split())
        bio_parts = []
        for bio in bios:
            bio_body = serialize(bio, article["url"], ids)
            if BeautifulSoup(bio_body, "lxml").get_text(strip=True):
                bio_parts.append(bio_body)
        if bio_parts:
            stats["bios"] += 1
        authors_list = article.get("authors") or []
        if authors_list:
            authors = ", ".join(authors_list[:-1]) + (" and " if len(authors_list) > 1 else "") + authors_list[-1]
        else:
            authors = "Palladium Magazine"
        cat = category_label(article.get("category", ""))
        bio_sec = ""
        if bio_parts:
            plural = "s" if len(bio_parts) > 1 else ""
            bio_sec = (
                f'<section class="author-bio" epub:type="contributors">\n'
                f'<h3 class="bio-heading">About the Author{plural}</h3>\n'
                + "\n".join(bio_parts)
                + "\n</section>\n"
            )
        doc = (
            XHTML_HEAD.format(title=esc(article["title"]))
            + f"""<section class="chapter" epub:type="chapter">
<header class="article-header">
<p class="kicker">{esc(cat)}</p>
<h1 class="article-title">{esc(article['title'])}</h1>
<p class="article-meta"><span class="byline">By {esc(authors)}</span> · <span class="date">{esc(fmt_date(article['date']))}</span> · <span class="category">{esc(cat)}</span></p>
<p class="article-url">Original: <a href="{esc(article['url'])}">{esc(article['url'])}</a></p>
</header>
<div class="article-body">
{body}
</div>
{bio_sec}</section>
</body>
</html>
"""
        )
        filename = f"chap_{article['index']:03d}.xhtml"
        chapters.append({
            "a": article,
            "fn": filename,
            "doc": doc,
            "words": words,
            "year": article["date"][:4],
            "cat": cat,
        })
        if words < 20:
            empty.append((article["index"], article["title"], words))

    print("chapters", len(chapters), "empty/short", empty)
    print(stats)

    years = sorted({c["year"] for c in chapters}, reverse=True)
    year_counts = Counter(c["year"] for c in chapters)
    cat_counts = Counter(c["cat"] for c in chapters)
    newest = articles[0]["date"]
    oldest = articles[-1]["date"]
    dates = [a["date"] for a in articles]
    title = book_title("Palladium Magazine", dates)
    span = year_span(dates)

    title_doc = XHTML_HEAD.format(title=esc(title)) + f"""<section class="titlepage" epub:type="titlepage">
<p class="tp-kicker">Palladium Magazine</p>
<h1 class="tp-title">Palladium Magazine:<br/>Complete Archive</h1>
<p class="tp-range">{esc(span)}</p>
<hr class="tp-rule"/>
<p class="tp-summary">{len(chapters)} articles, podcasts, salons, and print-edition announcements<br/>published from {fmt_date(oldest)} to {fmt_date(newest)}</p>
<table class="tp-table">
<tbody>
""" + "\n".join(f"<tr><td>{year}</td><td>{year_counts[year]} pieces</td></tr>" for year in years) + """
</tbody>
</table>
<p class="tp-cats">""" + " · ".join(f"{k}: {v}" for k, v in cat_counts.most_common()) + """</p>
<p class="tp-note">Article text only. Website navigation, related posts, subscription boxes, reader comments, and embedded media players have been removed; image captions and links to audio/video are retained. Each chapter links to the original article.</p>
<p class="tp-src"><a href="https://www.palladiummag.com/">www.palladiummag.com</a></p>
</section>
</body>
</html>
"""

    by_year = [(year, [c for c in chapters if c["year"] == year]) for year in years]
    nav = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head><meta charset="utf-8"/><title>Contents</title><link rel="stylesheet" type="text/css" href="style.css"/></head>
<body>
<nav epub:type="toc" id="toc">
<h1>Contents</h1>
<ol>
<li><a href="title.xhtml">Title Page</a></li>
"""
    for year, items in by_year:
        nav += f"<li><span>{year}</span>\n<ol>\n" + "\n".join(
            f'<li><a href="{c["fn"]}">{esc(c["a"]["title"])}</a></li>' for c in items
        ) + "\n</ol>\n</li>\n"
    nav += """</ol>
</nav>
<nav epub:type="landmarks" id="landmarks" hidden="hidden">
<ol><li><a epub:type="toc" href="#toc">Contents</a></li><li><a epub:type="bodymatter" href="title.xhtml">Start</a></li></ol>
</nav>
</body>
</html>
"""
    uid = stable_uuid("palladium-magazine-complete-archive")
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="en">
<head>
<meta name="dtb:uid" content="{uid}"/>
<meta name="dtb:depth" content="2"/>
<meta name="dtb:totalPageCount" content="0"/>
<meta name="dtb:maxPageNumber" content="0"/>
</head>
<docTitle><text>{esc(title)}</text></docTitle>
<docAuthor><text>Palladium Magazine</text></docAuthor>
<navMap>
<navPoint id="np-title" playOrder="1"><navLabel><text>Title Page</text></navLabel><content src="title.xhtml"/></navPoint>
"""
    play_order = 2
    for year, items in by_year:
        ncx += (
            f'<navPoint id="np-y{year}" playOrder="{play_order}">'
            f"<navLabel><text>{year}</text></navLabel>"
            f'<content src="{items[0]["fn"]}"/>\n'
        )
        play_order += 1
        for chapter in items:
            ncx += (
                f'<navPoint id="np-{chapter["a"]["index"]}" playOrder="{play_order}">'
                f'<navLabel><text>{esc(chapter["a"]["title"])}</text></navLabel>'
                f'<content src="{chapter["fn"]}"/></navPoint>\n'
            )
            play_order += 1
        ncx += "</navPoint>\n"
    ncx += "</navMap>\n</ncx>\n"

    modified = utc_modified()
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id" xml:lang="en">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="pub-id">{uid}</dc:identifier>
<dc:title>{esc(title)}</dc:title>
<dc:creator id="creator">Palladium Magazine</dc:creator>
<dc:language>en</dc:language>
<dc:publisher>Palladium Magazine</dc:publisher>
<dc:source>https://www.palladiummag.com/</dc:source>
<dc:description>Complete archive of Palladium Magazine, {len(chapters)} pieces published {fmt_date(oldest)} to {fmt_date(newest)}. Article text only.</dc:description>
<meta property="dcterms:modified">{modified}</meta>
</metadata>
<manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="css" href="style.css" media-type="text/css"/>
<item id="title" href="title.xhtml" media-type="application/xhtml+xml"/>
""" + "\n".join(
        f'<item id="c{c["a"]["index"]}" href="{c["fn"]}" media-type="application/xhtml+xml"/>' for c in chapters
    ) + """
</manifest>
<spine toc="ncx">
<itemref idref="title"/>
<itemref idref="nav"/>
""" + "\n".join(f'<itemref idref="c{c["a"]["index"]}"/>' for c in chapters) + """
</spine>
</package>
"""
    files = [
        ("OEBPS/content.opf", opf),
        ("OEBPS/toc.ncx", ncx),
        ("OEBPS/nav.xhtml", nav),
        ("OEBPS/style.css", CSS),
        ("OEBPS/title.xhtml", title_doc),
    ]
    for chapter in chapters:
        files.append(("OEBPS/" + chapter["fn"], chapter["doc"]))
    write_epub(output_path, files)
    meta = [
        {
            "index": c["a"]["index"],
            "fn": c["fn"],
            "words": c["words"],
            "year": c["year"],
            "cat": c["cat"],
            "title": c["a"]["title"],
        }
        for c in chapters
    ]
    with open(os.path.join(data_dir, "epub_chapters.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, indent=1)
    print("wrote", output_path, os.path.getsize(output_path))
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=os.path.join("data", "palladium"))
    parser.add_argument("--output", default=os.path.join("output", "Palladium-Magazine-Complete.epub"))
    parser.add_argument("--force-refetch", action="store_true")
    parser.add_argument("--delay", type=float, default=0.3)
    args = parser.parse_args()
    with open(os.path.join(args.data_dir, "articles.json"), encoding="utf-8") as handle:
        articles = json.load(handle)
    download_html(
        articles,
        os.path.join(args.data_dir, "html_cache"),
        force_refetch=args.force_refetch,
        delay=args.delay,
    )
    build_epub(args.data_dir, args.output)


if __name__ == "__main__":
    main()
