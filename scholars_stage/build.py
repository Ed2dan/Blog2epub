#!/usr/bin/env python3
"""Build The Scholar's Stage complete-archive EPUB from WP REST API content."""
from __future__ import annotations

import argparse
import collections
import datetime
import html
import json
import os
import re
import urllib.parse
from urllib.parse import urlsplit, urlunsplit

import html5lib
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

from common.epub import book_title, stable_uuid, utc_modified, write_epub, year_span

AUTHOR = "Tanner Greer"
LANG = "en"

DROP_TAGS = {
    "script", "style", "noscript", "form", "input", "button", "select", "textarea",
    "svg", "canvas", "link", "meta", "template", "map", "area",
}
ALLOWED = {
    "p", "div", "span", "a", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "ul", "ol", "li",
    "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "colgroup", "col",
    "em", "i", "strong", "b", "u", "s", "strike", "del", "ins", "sup", "sub", "br", "hr",
    "figure", "figcaption", "pre", "code", "small", "cite", "q", "dl", "dt", "dd", "section",
    "abbr", "mark", "kbd", "samp", "var", "time",
}
RENAME = {
    "strike": "s", "center": "div", "font": "span", "blokcquote": "blockquote",
    "blobkquote": "blockquote", "article": "div", "header": "div", "footer": "div",
    "main": "div", "aside": "div", "nav": "div",
}
UNWRAP = {"o:p", "http:", "qiushi"}
VOID = {"br", "hr", "col"}
PHRASING_CONTAINERS = {
    "span", "a", "b", "i", "em", "strong", "u", "s", "sup", "sub", "small", "cite", "q",
    "abbr", "mark", "code",
}
BLOCK_TAGS = {
    "p", "div", "blockquote", "ul", "ol", "table", "figure", "h1", "h2", "h3", "h4", "h5",
    "h6", "hr", "pre", "dl", "section", "figcaption",
}

XHTML_HEAD = """<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">
<head>
<meta charset="utf-8"/>
<title>%s</title>
<link rel="stylesheet" type="text/css" href="style.css"/>
</head>
<body>
"""

CSS = """@charset "utf-8";
body { margin: 0 5%; padding: 0; line-height: 1.55; font-family: Georgia, "Palatino Linotype", "Book Antiqua", serif; widows: 2; orphans: 2; }
p { margin: 0 0 0.8em 0; text-align: justify; hyphens: auto; -webkit-hyphens: auto; }
div { margin: 0; }
.chap-body > div { margin: 0 0 0.8em 0; }
h1, h2, h3, h4, h5, h6 { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; line-height: 1.25; text-align: left; page-break-after: avoid; break-after: avoid; margin: 1.4em 0 0.6em 0; }
h2 { font-size: 1.3em; }
h3 { font-size: 1.15em; }
h4, h5, h6 { font-size: 1.05em; }
a { color: inherit; text-decoration: underline; word-wrap: break-word; overflow-wrap: break-word; }
blockquote { margin: 1em 1.2em 1em 1.5em; padding: 0.1em 0 0.1em 0.9em; border-left: 3px solid #999; font-size: 0.97em; }
blockquote p, blockquote div { text-align: left; }
blockquote.tweet { font-size: 0.95em; }
ul, ol { margin: 0.4em 0 0.9em 0; padding-left: 1.6em; }
li { margin: 0.2em 0; }
table { border-collapse: collapse; margin: 1em auto; max-width: 100%; font-size: 0.92em; }
td, th { border: 1px solid #aaa; padding: 0.3em 0.5em; vertical-align: top; }
td.caption, .caption { border: none; text-align: center; font-size: 0.9em; font-style: italic; }
table.caption-only td { border: none; }
figcaption { font-size: 0.88em; font-style: italic; text-align: center; margin: 0.3em 0 1em 0; }
figure { margin: 1em 0; }
hr { border: 0; border-top: 1px solid #999; width: 40%; margin: 1.5em auto; }
sup, .sup { font-size: 0.75em; vertical-align: super; line-height: 0; }
sub, .sub { font-size: 0.75em; vertical-align: sub; line-height: 0; }
.it { font-style: italic; }
.bd { font-weight: bold; }
.ul-line { text-decoration: underline; }
.strike, strike, s, del { text-decoration: line-through; }
.center, .center p { text-align: center; }
.right { text-align: right; }
pre, code { font-family: monospace; font-size: 0.9em; white-space: pre-wrap; }
div.footnote { margin: 0.6em 0 0.9em 1.2em; padding: 0.2em 0 0.2em 0.8em; border-left: 2px dotted #aaa; font-size: 0.9em; }
div.footnote p { text-align: left; margin-bottom: 0.3em; }
.fn-marker { font-size: 0.75em; vertical-align: super; line-height: 0; font-weight: bold; margin-right: 0.25em; }
.fn-text { font-size: 0.9em; }
p:has(> .fn-text:only-child) { font-size: 0.92em; margin-left: 1em; }
.media-note, .image-note { font-size: 0.88em; font-style: italic; }
.block-note { display: block; text-align: center; margin: 0.8em 0; }
header.chap-head { margin: 1.5em 0 2em 0; padding-bottom: 0.8em; border-bottom: 1px solid #999; text-align: center; }
p.chap-num { text-align: center; font-size: 0.8em; letter-spacing: 0.1em; color: #777; margin: 0 0 0.4em 0; }
h1.chap-title { text-align: center; font-size: 1.6em; margin: 0.2em 0 0.6em 0; line-height: 1.25; }
p.chap-meta { text-align: center; font-size: 0.95em; margin: 0.2em 0; }
.chap-author { font-variant: small-caps; letter-spacing: 0.04em; }
p.chap-url { text-align: center; font-size: 0.75em; margin: 0.3em 0 0; word-wrap: break-word; }
div.heading-like { font-family: "Helvetica Neue", Helvetica, Arial, sans-serif; font-size: 1.3em; font-weight: bold; margin: 1.4em 0 0.6em 0; }
.titlepage { text-align: center; margin-top: 12%; }
.titlepage h1 { text-align: center; font-size: 2.1em; margin-bottom: 0.2em; }
.titlepage .subtitle { font-size: 1.2em; font-style: italic; margin-top: 0; }
.titlepage .author { font-size: 1.3em; margin-top: 1.6em; font-variant: small-caps; letter-spacing: 0.05em; }
.titlepage .summary { margin: 2.2em auto 0 auto; max-width: 28em; font-size: 0.95em; text-align: center; }
.titlepage .summary p { text-align: center; }
.titlepage .site { margin-top: 2em; font-size: 0.9em; }
"""


def parse_style(style: str) -> dict:
    parsed = {}
    for part in (style or "").split(";"):
        if ":" in part:
            key, value = part.split(":", 1)
            parsed[key.strip().lower()] = value.strip().lower()
    return parsed


def clean_href(href):
    if href is None:
        return None
    href = html.unescape(href).strip().strip("\u201c\u201d\"' ")
    if href.startswith("chrome-extension://"):
        match = re.search(r"https?://", href)
        if match:
            href = href[match.start():]
    if href.startswith("ttp://"):
        href = "h" + href
    if href.startswith("ttps://"):
        href = "h" + href
    href = href.split()[0] if href.split() else ""
    if href.startswith("doi:"):
        href = "https://doi.org/" + href[4:]
    if href.startswith("//"):
        href = "https:" + href
    match = re.match(r"^(https?://.+?)(https?://)", href)
    if match and href[match.end(1):] == href[:match.end(1)]:
        href = href[:match.end(1)]
    if href.endswith("]") and "[" not in href:
        href = href[:-1]
    if re.match(r"^(https?://|mailto:|#)", href, re.I):
        if href.startswith("#"):
            return href
        try:
            parts = urlsplit(href)
            host = parts.hostname or ""
        except Exception:
            return None
        if not host or " " in host or "%20" in parts.netloc.lower():
            return None
        safe = "/:?#@!$&'()*+,;=%-._~"
        return urlunsplit((
            parts.scheme,
            parts.netloc,
            urllib.parse.quote(parts.path, safe=safe),
            urllib.parse.quote(parts.query, safe=safe),
            urllib.parse.quote(parts.fragment, safe=safe),
        ))
    if href.startswith("/"):
        return "https://scholars-stage.org" + href
    return None


def media_url_from_object(obj):
    for param in obj.find_all("param"):
        if (param.get("name") or "").lower() in ("movie", "src", "url"):
            return param.get("value")
    return obj.get("data")


def yt_watch(url):
    match = re.search(r"youtube(?:-nocookie)?\.com/(?:embed/|v/)([\w-]{6,})", url or "")
    if match:
        return "https://www.youtube.com/watch?v=" + match.group(1)
    return url


def make_note(soup, label, url, cls):
    node = soup.new_tag("span")
    node["class"] = cls + " block-note"
    if url:
        anchor = soup.new_tag("a", href=url)
        anchor.string = label
        node.append(anchor)
    else:
        node.string = label
    return node


def serialize_et(el):
    if not isinstance(el.tag, str):
        return ""
    name = el.tag.split("}")[-1]
    attrs = ""
    for key, value in el.attrib.items():
        key = key.split("}")[-1]
        attrs += ' %s="%s"' % (key, html.escape(value, quote=True))
    if name in VOID:
        rendered = "<%s%s/>" % (name, attrs)
    else:
        rendered = "<%s%s>%s%s</%s>" % (
            name, attrs, html.escape(el.text or "", quote=False),
            "".join(serialize_et(child) for child in el), name,
        )
    return rendered + html.escape(el.tail or "", quote=False)


def repair_nesting(soup, body, stats):
    for heading in body.find_all(["h1", "h2", "h3", "h4", "h5", "h6"]):
        if any(isinstance(child, Tag) and child.name in BLOCK_TAGS for child in heading.find_all(True)):
            heading.name = "div"
            classes = heading.get("class", "")
            if isinstance(classes, str):
                classes = classes.split()
            heading["class"] = (classes or []) + ["heading-like"]
            stats["heading_with_block_converted"] += 1
    changed = True
    guard = 0
    while changed and guard < 50:
        changed = False
        guard += 1
        for node in list(body.find_all(True)):
            if node.parent is None:
                continue
            if node.name in PHRASING_CONTAINERS and any(
                isinstance(child, Tag) and child.name in BLOCK_TAGS for child in node.children
            ):
                def clone_shell():
                    clone = soup.new_tag(node.name)
                    clone.attrs = dict(node.attrs)
                    return clone

                pieces = []
                current = clone_shell()
                for child in list(node.children):
                    if isinstance(child, Tag) and child.name in BLOCK_TAGS:
                        pieces.append(current)
                        child.extract()
                        pieces.append(child)
                        current = clone_shell()
                        if "id" in current.attrs:
                            del current["id"]
                    else:
                        child.extract()
                        current.append(child)
                pieces.append(current)
                for piece in pieces:
                    if isinstance(piece, Tag) and piece.name == node.name and not piece.contents and not piece.get("id"):
                        continue
                    node.insert_before(piece)
                node.decompose()
                stats["inline_split_around_block"] += 1
                changed = True
        for paragraph in list(body.find_all("p")):
            if any(isinstance(child, Tag) and child.name in BLOCK_TAGS for child in paragraph.find_all(True)):
                paragraph.name = "div"
                stats["p_with_block_to_div"] += 1
                changed = True
    for item in list(body.find_all("li")):
        if item.parent is not None and item.parent.name not in ("ul", "ol", "menu"):
            stats["orphan_li_seen"] += 1
    parents = {
        item.parent
        for item in body.find_all("li")
        if item.parent is not None and item.parent.name not in ("ul", "ol")
    }
    for parent in list(parents):
        kids = list(parent.children)
        run = []

        def flush():
            if run:
                unordered = soup.new_tag("ul")
                run[0].insert_before(unordered)
                for entry in run:
                    entry.extract()
                    unordered.append(entry)
                run.clear()

        for kid in kids:
            if isinstance(kid, Tag) and kid.name == "li":
                run.append(kid)
            elif isinstance(kid, NavigableString) and not kid.strip() and run:
                continue
            else:
                flush()
        flush()
        stats["orphan_li_wrapped"] += 1
    for listing in list(body.find_all(["ul", "ol"])):
        for child in list(listing.children):
            if isinstance(child, Tag) and child.name not in ("li", "script", "template"):
                wrapper = soup.new_tag("li")
                child.insert_before(wrapper)
                child.extract()
                wrapper.append(child)
                stats["non_li_in_list_wrapped"] += 1


def clean(raw: str, idx: int, stats: collections.Counter) -> str:
    soup = BeautifulSoup(raw, "lxml")
    body = soup.body or soup
    for comment in body.find_all(string=lambda t: isinstance(t, Comment)):
        comment.extract()
    for text_node in body.find_all(string=True):
        original = str(text_node)
        cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffe\uffff]", "", original)
        if cleaned != original:
            stats["control_chars_removed"] += 1
            text_node.replace_with(NavigableString(cleaned))
    for selector in [
        "#comments", ".comments-area", ".comment-respond", "#respond", ".sharedaddy",
        ".jp-relatedposts", ".sd-sharing-enabled", ".addtoany_share_save_container",
        ".robots-nocontent", ".comment-list", "#comments",
    ]:
        for node in body.select(selector):
            stats["junk_blocks_removed"] += 1
            node.decompose()
    for node in body.find_all(list(DROP_TAGS)):
        stats["dropped_" + node.name] += 1
        node.decompose()
    for node in body.find_all("iframe"):
        url = yt_watch(node.get("src"))
        label = "[Embedded video: %s]" % url if url else "[Embedded video]"
        node.replace_with(make_note(soup, label, url, "media-note"))
        stats["iframes_to_links"] += 1
    for node in body.find_all("object"):
        url = yt_watch(media_url_from_object(node))
        label = "[Embedded video: %s]" % url if url else "[Embedded video]"
        node.replace_with(make_note(soup, label, url, "media-note"))
        stats["objects_to_links"] += 1
    for node in body.find_all(["embed"]):
        url = yt_watch(node.get("src"))
        node.replace_with(make_note(soup, "[Embedded media: %s]" % url if url else "[Embedded media]", url, "media-note"))
        stats["embeds_to_links"] += 1
    for node in body.find_all(["audio", "video"]):
        url = node.get("src")
        if not url:
            source = node.find("source")
            url = source.get("src") if source else None
        kind = "audio" if node.name == "audio" else "video"
        node.replace_with(make_note(
            soup,
            "[%s: %s]" % (kind.capitalize(), url) if url else "[%s]" % kind.capitalize(),
            url,
            "media-note",
        ))
        stats["av_to_links"] += 1
    for node in body.find_all("param"):
        node.decompose()
    for img in body.find_all("img"):
        stats["images_removed"] += 1
        alt = (img.get("alt") or "").strip()
        parent = img.parent
        img.decompose()
        if parent is not None and parent.name == "a" and not parent.get_text(strip=True) and not parent.find(["img"]):
            href = clean_href(parent.get("href"))
            image_link = bool(href and re.search(r"\.(jpe?g|png|gif|webp|bmp|svg)(\?|$)", href, re.I))
            if image_link or (href and "imageanchor" in parent.attrs):
                span = soup.new_tag("span")
                span["class"] = "image-note"
                span.string = "[Image%s: view online]" % (" – " + alt if alt else "")
                parent.append(span)
                stats["image_links_kept"] += 1
            elif alt:
                parent.append(NavigableString(alt))
        elif alt:
            pass
    for node in list(body.find_all(True)):
        if node.parent is None and node is not body:
            continue
        name = node.name
        if name in UNWRAP or ":" in name:
            node.unwrap()
            continue
        if name in RENAME:
            node.name = RENAME[name]
            if name == "center":
                node["class"] = (node.get("class") or []) + ["center"]
            name = node.name
        if name not in ALLOWED and name not in ("body", "html"):
            stats["unwrapped_" + name] += 1
            node.unwrap()
    for node in body.find_all(True):
        classes = set()
        old = node.get("class") or []
        style = parse_style(node.get("style"))
        align = (node.get("align") or "").lower()
        text_align = style.get("text-align", align)
        if text_align in ("center", "right"):
            classes.add(text_align)
        if "center" in old:
            classes.add("center")
        if node.name in ("div", "p", "span"):
            if "footnote" in old or "wp-block-scholars-footnote" in old:
                classes.add("footnote")
            if "scholars-stage-footnote" in old or "MsoFootnoteText" in old:
                classes.add("fn-text")
            if "footnote-marker" in old:
                classes.add("fn-marker")
            if "image-note" in old:
                classes.add("image-note")
        if node.name == "blockquote" and "twitter-tweet" in old:
            classes.add("tweet")
        if node.name in ("td", "th") and "tr-caption" in old:
            classes.add("caption")
        if "media-note" in old:
            classes.add("media-note")
        if style.get("font-style") == "italic" and node.name not in ("i", "em"):
            classes.add("it")
        if style.get("font-weight") in ("bold", "700", "800", "900") and node.name not in ("b", "strong"):
            classes.add("bd")
        decoration = style.get("text-decoration", "") + style.get("text-decoration-line", "")
        if "underline" in decoration and node.name != "u":
            classes.add("ul-line")
        if "line-through" in decoration:
            classes.add("strike")
        vertical = style.get("vertical-align", "")
        if vertical == "super" and node.name != "sup":
            classes.add("sup")
        if vertical == "sub" and node.name != "sub":
            classes.add("sub")
        keep = {}
        if node.name == "a":
            href = clean_href(node.get("href"))
            if href:
                keep["href"] = href
            elif node.get("href"):
                stats["bad_href_dropped"] += 1
        if node.name in ("td", "th"):
            for attr in ("colspan", "rowspan"):
                value = node.get(attr)
                if value and str(value).isdigit() and int(value) > 1:
                    keep[attr] = str(value)
        if node.name == "ol":
            if node.get("start") and str(node.get("start")).lstrip("-").isdigit():
                keep["start"] = str(node.get("start"))
        id_value = node.get("id")
        if not id_value and node.name == "a" and node.get("name"):
            id_value = node.get("name")
        if id_value:
            id_value = re.sub(r"[^\w\-.:]", "_", id_value)
            if not re.match(r"^[A-Za-z_]", id_value):
                id_value = "a" + id_value
            keep["id"] = "c%d-%s" % (idx, id_value)
        node.attrs = keep
        if classes:
            node["class"] = " ".join(sorted(classes))
    for anchor in body.find_all("a", href=True):
        if anchor["href"].startswith("#"):
            frag = anchor["href"][1:]
            frag = re.sub(r"[^\w\-.:]", "_", frag)
            if not re.match(r"^[A-Za-z_]", frag):
                frag = "a" + frag
            anchor["href"] = "#c%d-%s" % (idx, frag)
    seen = set()
    for node in body.find_all(attrs={"id": True}):
        ident = node["id"]
        if ident in seen:
            del node["id"]
        else:
            seen.add(ident)
    for heading in body.find_all("h1"):
        heading.name = "h2"
    for anchor in body.find_all("a"):
        if not anchor.get_text(strip=True) and not anchor.get("id") and not anchor.find(["br", "hr"]):
            anchor.decompose()
    changed = True
    while changed:
        changed = False
        for node in body.find_all(["div", "p", "span", "figure", "center", "section"]):
            if node.parent is None:
                continue
            if node.get_text(strip=True).replace("\xa0", "").strip():
                continue
            if node.find(["br", "hr", "table"]):
                continue
            if node.get("id"):
                continue
            node.decompose()
            changed = True
    for table in body.find_all("table"):
        if not table.get_text(strip=True).replace("\xa0", "").strip():
            table.decompose()
    for caption in body.find_all("figcaption"):
        if not caption.find_parent("figure"):
            caption.name = "p"
            caption["class"] = "caption center"
    for listing in body.find_all(["ul", "ol"]):
        if not listing.find("li") and not listing.get_text(strip=True).replace("\xa0", "").strip():
            listing.decompose()
    repair_nesting(soup, body, stats)
    repair_nesting(soup, body, stats)
    ids_now = {node.get("id") for node in body.find_all(attrs={"id": True})}
    for anchor in body.find_all("a", href=True):
        if anchor["href"].startswith("#") and anchor["href"][1:] not in ids_now:
            del anchor["href"]
            stats["dangling_fragment_unlinked"] += 1
    fragment = "".join(str(child) for child in body.children)
    doc = html5lib.parse("<div>" + fragment + "</div>", treebuilder="etree", namespaceHTMLElements=False)
    root = None
    for el in doc.iter():
        if isinstance(el.tag, str) and el.tag == "div":
            root = el
            break
    return html.escape(root.text or "", quote=False) + "".join(serialize_et(child) for child in root)


def fmt_date(iso_date: str) -> str:
    parsed = datetime.date.fromisoformat(iso_date)
    return "%s %d, %d" % (parsed.strftime("%B"), parsed.day, parsed.year)


def chapter_xhtml(article, post, content: str) -> tuple[str, str]:
    title = html.unescape(post["title"]["rendered"]).strip()
    title_e = html.escape(title)
    url = html.escape(article["url"], quote=True)
    doc = XHTML_HEAD % title_e
    doc += '<section class="chapter" id="chap" epub:type="chapter">\n'
    doc += '<header class="chap-head">\n'
    doc += '<p class="chap-num">#%d</p>\n' % article["index"]
    doc += '<h1 class="chap-title">%s</h1>\n' % title_e
    doc += '<p class="chap-meta"><span class="chap-author">%s</span> · <span class="chap-date">%s</span></p>\n' % (
        AUTHOR, fmt_date(article["date"])
    )
    doc += '<p class="chap-url"><a href="%s">%s</a></p>\n' % (url, html.escape(article["url"]))
    doc += "</header>\n"
    doc += '<div class="chap-body">\n%s\n</div>\n' % content
    doc += "</section>\n</body>\n</html>\n"
    return title, doc


def load_posts(data_dir: str) -> tuple[list[dict], dict]:
    articles_path = os.path.join(data_dir, "articles.json")
    posts_path = os.path.join(data_dir, "posts.json")
    with open(articles_path, encoding="utf-8") as handle:
        articles = json.load(handle)
    with open(posts_path, encoding="utf-8") as handle:
        posts = json.load(handle)
    by_id = {post["id"]: post for post in posts}
    article_ids = {article["id"] for article in articles}
    if article_ids != set(by_id):
        raise RuntimeError("articles.json and posts.json ID sets do not match")
    if [article["index"] for article in articles] != list(range(1, len(articles) + 1)):
        raise RuntimeError("articles.json index values are not a contiguous 1..N sequence")
    for article in articles:
        post = by_id[article["id"]]
        if article["url"].rstrip("/") != post["link"].rstrip("/"):
            raise RuntimeError(f"URL mismatch for post {article['id']}")
        if article["date"] != post["date"][:10]:
            raise RuntimeError(f"date mismatch for post {article['id']}")
        content = (post.get("content") or {}).get("rendered")
        if content is None:
            raise RuntimeError(f"missing content.rendered for post {article['id']}")
    return articles, by_id


def build_epub(data_dir: str, output_path: str) -> str:
    articles, by_id = load_posts(data_dir)
    if not articles:
        raise RuntimeError("no Scholar's Stage articles to package")
    stats = collections.Counter()
    chapters = []
    for article in articles:
        raw = by_id[article["id"]]["content"]["rendered"]
        content = clean(raw, article["index"], stats)
        title, doc = chapter_xhtml(article, by_id[article["id"]], content)
        chapters.append({"a": article, "title": title, "doc": doc, "content": content})

    by_year = collections.OrderedDict()
    for chapter in chapters:
        by_year.setdefault(chapter["a"]["date"][:4], []).append(chapter)
    years = list(by_year.keys())

    newest, oldest = articles[0]["date"], articles[-1]["date"]
    dates = [article["date"] for article in articles]
    title = book_title("The Scholar's Stage", dates)
    span = year_span(dates)

    title_page = XHTML_HEAD % html.escape(title)
    title_page += '<section class="titlepage" epub:type="titlepage">\n'
    title_page += "<h1>The Scholar&#8217;s Stage</h1>\n"
    title_page += '<p class="subtitle">Complete Archive (%s)</p>\n' % html.escape(span).replace("–", "&#8211;")
    title_page += '<p class="author">%s</p>\n' % AUTHOR
    title_page += '<div class="summary">\n'
    title_page += "<p>%d articles, from %s to %s.</p>\n" % (len(chapters), fmt_date(oldest), fmt_date(newest))
    title_page += (
        "<p>Arranged from newest to oldest and grouped by year. Article text only; "
        "reader comments are not included. Images and embedded media are not included; "
        "where an image or video was linked, a link to view it online is kept.</p>\n"
    )
    title_page += "</div>\n"
    title_page += '<p class="site"><a href="https://scholars-stage.org/">scholars-stage.org</a></p>\n'
    title_page += "</section>\n</body>\n</html>\n"

    nav = [
        '<?xml version="1.0" encoding="utf-8"?>', "<!DOCTYPE html>",
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="en" lang="en">',
        '<head><meta charset="utf-8"/><title>Contents</title><link rel="stylesheet" type="text/css" href="style.css"/></head>',
        "<body>", '<nav epub:type="toc" id="toc"><h1>Contents</h1>', "<ol>",
        '<li><a href="title.xhtml">Title Page</a></li>',
    ]
    for year in years:
        nav.append("<li><span>%s</span><ol>" % year)
        for chapter in by_year[year]:
            nav.append('<li><a href="chap_%03d.xhtml">%s</a></li>' % (
                chapter["a"]["index"], html.escape(chapter["title"])
            ))
        nav.append("</ol></li>")
    nav += ["</ol>", "</nav>", "</body>", "</html>", ""]
    nav_doc = "\n".join(nav)

    uid = stable_uuid("https://scholars-stage.org/epub/complete-archive")
    ncx = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="en">',
        "<head>", '<meta name="dtb:uid" content="%s"/>' % uid,
        '<meta name="dtb:depth" content="2"/>',
        '<meta name="dtb:totalPageCount" content="0"/>',
        '<meta name="dtb:maxPageNumber" content="0"/>',
        "</head>",
        "<docTitle><text>%s</text></docTitle>" % html.escape(title),
        "<docAuthor><text>%s</text></docAuthor>" % AUTHOR,
        "<navMap>",
    ]
    order = 1
    ncx.append(
        '<navPoint id="np-title" playOrder="%d"><navLabel><text>Title Page</text></navLabel>'
        '<content src="title.xhtml"/></navPoint>' % order
    )
    for year in years:
        order += 1
        first_idx = by_year[year][0]["a"]["index"]
        ncx.append(
            '<navPoint id="np-y%s" playOrder="%d"><navLabel><text>%s</text></navLabel>'
            '<content src="chap_%03d.xhtml#chap"/>' % (year, order, year, first_idx)
        )
        for chapter in by_year[year]:
            order += 1
            ncx.append(
                '<navPoint id="np-%03d" playOrder="%d"><navLabel><text>%s</text></navLabel>'
                '<content src="chap_%03d.xhtml"/></navPoint>' % (
                    chapter["a"]["index"], order, html.escape(chapter["title"]), chapter["a"]["index"]
                )
            )
        ncx.append("</navPoint>")
    ncx += ["</navMap>", "</ncx>", ""]
    ncx_doc = "\n".join(ncx)

    opf = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="en">',
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">',
        '<dc:identifier id="bookid">%s</dc:identifier>' % uid,
        "<dc:title>%s</dc:title>" % html.escape(title),
        '<dc:creator id="creator">%s</dc:creator>' % AUTHOR,
        '<meta refines="#creator" property="role" scheme="marc:relators">aut</meta>',
        "<dc:language>%s</dc:language>" % LANG,
        "<dc:source>https://scholars-stage.org/</dc:source>",
        (
            "<dc:description>All %d articles published on The Scholar&#8217;s Stage by %s, %s to %s. "
            "Article text only, without reader comments.</dc:description>"
        ) % (len(chapters), AUTHOR, fmt_date(oldest), fmt_date(newest)),
        '<meta property="dcterms:modified">%s</meta>' % utc_modified(),
        "</metadata>",
        "<manifest>",
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        '<item id="title" href="title.xhtml" media-type="application/xhtml+xml"/>',
    ]
    for chapter in chapters:
        opf.append(
            '<item id="chap_%03d" href="chap_%03d.xhtml" media-type="application/xhtml+xml"/>'
            % (chapter["a"]["index"], chapter["a"]["index"])
        )
    opf += ["</manifest>", '<spine toc="ncx">', '<itemref idref="title"/>']
    for chapter in chapters:
        opf.append('<itemref idref="chap_%03d"/>' % chapter["a"]["index"])
    opf += ["</spine>", "</package>", ""]
    opf_doc = "\n".join(opf)

    files = [
        ("OEBPS/content.opf", opf_doc),
        ("OEBPS/toc.ncx", ncx_doc),
        ("OEBPS/nav.xhtml", nav_doc),
        ("OEBPS/style.css", CSS),
        ("OEBPS/title.xhtml", title_page),
    ]
    for chapter in chapters:
        files.append(("OEBPS/chap_%03d.xhtml" % chapter["a"]["index"], chapter["doc"]))
    write_epub(output_path, files)

    meta = [
        {
            "index": chapter["a"]["index"],
            "title": chapter["title"],
            "textlen": len(BeautifulSoup(chapter["content"], "lxml").get_text(" ", strip=True)),
        }
        for chapter in chapters
    ]
    with open(os.path.join(data_dir, "epub_build_meta.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=1)
    print("wrote", output_path, os.path.getsize(output_path))
    print("years", {year: len(by_year[year]) for year in years})
    print(dict(stats))
    return output_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=os.path.join("data", "scholars_stage"))
    parser.add_argument("--output", default=os.path.join("output", "The-Scholars-Stage-Complete.epub"))
    args = parser.parse_args()
    build_epub(args.data_dir, args.output)


if __name__ == "__main__":
    main()
