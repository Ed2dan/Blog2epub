#!/usr/bin/env python3
"""Collect every historical post published on Palladium Magazine.

The WordPress REST API is disabled on this site, the All in One SEO sitemap is a
frozen historical snapshot, and the main listing omits at least one published
post. Discovery therefore unions:

1. the main listing, paginated until 404,
2. every category archive,
3. every author archive,
4. every post URL in the XML sitemap,

deduplicated by WordPress post ID.

On re-runs the same discovery is repeated so newly published posts are picked up.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common.http import HttpClient

BASE = "https://www.palladiummag.com"
POST_URL_RE = re.compile(r"^https://www\.palladiummag\.com/20\d\d/\d\d/\d\d/[^/]+/?$")
AUTHOR_RE = re.compile(r'palladiummag\.com/author/([^/"\'?#]+)/')


def clean(text: str) -> str:
    text = html.unescape(text or "")
    return re.sub(r"\s+", " ", text).strip()


def norm_url(url: str) -> str:
    url = (url or "").strip().split("#")[0].split("?")[0]
    url = url.replace("http://", "https://").replace("https://palladiummag.com", BASE)
    if url and not url.endswith("/"):
        url += "/"
    return url


def parse_cards(page_html: str) -> list[dict]:
    soup = BeautifulSoup(page_html, "html.parser")
    out = []
    for art in soup.find_all("article"):
        pid = art.get("id") or ""
        match = re.match(r"post-(\d+)$", pid)
        if not match:
            continue
        classes = art.get("class", [])
        if "type-post" not in classes:
            continue
        title_el = art.find(class_="entry-title")
        link_el = art.find("a", class_="entry-permalink")
        if link_el is None and title_el is not None:
            link_el = title_el.find_parent("a", href=True)
        time_el = art.find("time")
        authors = []
        for author in art.select(".author"):
            name = clean(author.get_text(""))
            if name and name not in authors:
                authors.append(name)
        author_slugs = sorted({
            AUTHOR_RE.search(a["href"]).group(1)
            for a in art.select("a.author[href]")
            if AUTHOR_RE.search(a["href"])
        })
        out.append({
            "post_id": int(match.group(1)),
            "title": clean(title_el.get_text("")) if title_el else "",
            "url": norm_url(link_el["href"]) if link_el is not None else "",
            "datetime": time_el.get("datetime") if time_el else "",
            "authors": authors,
            "author_slugs": author_slugs,
            "categories": [c[len("category-"):] for c in classes if c.startswith("category-")],
        })
    return out


def parse_single(page_html: str, url: str) -> dict | None:
    soup = BeautifulSoup(page_html, "html.parser")
    art = soup.find("article", id=re.compile(r"^post-\d+$"))
    body_classes = soup.body.get("class", []) if soup.body else []
    if art is None or "single-post" not in body_classes:
        return None
    pid = int(art["id"].split("-")[1])
    classes = art.get("class", [])
    title_el = art.find(class_="entry-title") or soup.find("h1", class_="entry-title")
    canon = soup.find("link", rel="canonical")
    dt = ""
    meta = soup.find("meta", property="article:published_time")
    time_el = art.find("time")
    if time_el is not None and time_el.get("datetime"):
        dt = time_el["datetime"]
    elif meta is not None:
        dt = meta.get("content", "")
    authors, slugs = [], []
    for author in art.select("a.author"):
        name = clean(author.get_text(""))
        if name and name not in authors:
            authors.append(name)
        href = author.get("href")
        if href and AUTHOR_RE.search(href):
            slugs.append(AUTHOR_RE.search(href).group(1))
    if not authors:
        meta_author = soup.find("meta", attrs={"name": "author"})
        if meta_author is not None:
            authors = [clean(meta_author.get("content"))]
    return {
        "post_id": pid,
        "title": clean(title_el.get_text("")) if title_el else "",
        "url": norm_url(canon["href"]) if canon is not None else norm_url(url),
        "datetime": dt,
        "authors": authors,
        "author_slugs": sorted(set(slugs)),
        "categories": [c[len("category-"):] for c in classes if c.startswith("category-")],
    }


def crawl_paginated(client: HttpClient, first_url: str, label: str, log: list) -> list[dict]:
    cards, pages, page = [], 0, 1
    while True:
        url = first_url if page == 1 else urljoin(first_url, f"page/{page}/")
        response = client.get(url)
        if response.status_code != 200:
            break
        found = parse_cards(response.text)
        if not found:
            break
        cards.extend(found)
        pages += 1
        page += 1
        if page > 500:
            break
    log.append({
        "source": label,
        "pages": pages,
        "cards": len(cards),
        "unique_posts": len({c["post_id"] for c in cards}),
    })
    return cards


def probe_rest(client: HttpClient) -> dict:
    result = {}
    endpoints = [
        ("posts", f"{BASE}/wp-json/wp/v2/posts?per_page=100&page=1"),
        ("types", f"{BASE}/wp-json/wp/v2/types"),
        ("users", f"{BASE}/wp-json/wp/v2/users"),
        ("rest_route_posts", f"{BASE}/?rest_route=/wp/v2/posts&per_page=100"),
    ]
    for name, url in endpoints:
        response = client.get(url)
        content_type = response.headers.get("content-type", "")
        result[name] = {
            "url": url,
            "status": response.status_code,
            "content_type": content_type,
            "x_wp_total": response.headers.get("X-WP-Total"),
            "x_wp_totalpages": response.headers.get("X-WP-TotalPages"),
            "json": "json" in content_type,
        }
    return result


def fetch_rest_posts(client: HttpClient) -> list[dict]:
    cards, page = [], 1
    users = {}
    users_response = client.get(f"{BASE}/wp-json/wp/v2/users?per_page=100")
    if users_response.status_code == 200 and "json" in users_response.headers.get("content-type", ""):
        for user in users_response.json():
            users[user["id"]] = user["name"]
    while True:
        response = client.get(f"{BASE}/wp-json/wp/v2/posts?per_page=100&page={page}&_embed=author")
        if response.status_code != 200:
            break
        data = response.json()
        if not data:
            break
        for post in data:
            names = []
            for author in post.get("_embedded", {}).get("author", []) or []:
                if isinstance(author, dict) and author.get("name"):
                    names.append(clean(author["name"]))
            if not names and post.get("author") in users:
                names = [users[post["author"]]]
            cards.append({
                "post_id": post["id"],
                "title": clean(post["title"]["rendered"]),
                "url": norm_url(post["link"]),
                "datetime": post["date"],
                "authors": names,
                "author_slugs": [],
                "categories": [],
            })
        total_pages = int(response.headers.get("X-WP-TotalPages", "1") or 1)
        if page >= total_pages:
            break
        page += 1
    return cards


def fetch_sitemaps(client: HttpClient) -> dict:
    info = {"index_url": f"{BASE}/sitemap.xml", "sitemaps": {}, "post_urls": []}
    response = client.get(f"{BASE}/sitemap.xml")
    info["index_status"] = response.status_code
    subs = []
    if response.status_code == 200:
        match = re.search(r"generated on ([^-]+?) by", response.text)
        info["generated_on"] = match.group(1).strip() if match else None
        subs = [s.strip() for s in re.findall(r"<loc>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</loc>", response.text)]
    if not subs:
        subs = [f"{BASE}/post-sitemap.xml"]
    for sitemap in subs:
        sub = client.get(sitemap)
        locs = (
            [norm_url(s) for s in re.findall(r"<loc>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</loc>", sub.text)]
            if sub.status_code == 200 else []
        )
        info["sitemaps"][sitemap] = {"status": sub.status_code, "urls": len(locs)}
        if "post-sitemap" in sitemap:
            info["post_urls"].extend(u for u in locs if POST_URL_RE.match(u))
    info["post_urls"] = sorted(set(info["post_urls"]))
    return info


def feed_links(client: HttpClient, url: str) -> tuple[int, list[str]]:
    response = client.get(url)
    if response.status_code != 200:
        return response.status_code, []
    try:
        root = ET.fromstring(response.content)
    except ET.ParseError:
        return response.status_code, []
    return response.status_code, [norm_url(item.findtext("link") or "") for item in root.iter("item")]


def sort_key(post: dict):
    try:
        parsed = datetime.fromisoformat(post["datetime"])
    except ValueError:
        parsed = datetime.min
    return (post["datetime"][:10], parsed.replace(tzinfo=None), post["post_id"])


def write_outputs(out_dir: str, rows: list[dict], verification: dict) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "articles.json"), "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "articles.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["index", "date", "title", "authors", "url", "category", "post_id"])
        for row in rows:
            writer.writerow([
                row["index"], row["date"], row["title"], "; ".join(row["authors"]),
                row["url"], row["category"], row["post_id"],
            ])
    by_year: dict[str, list] = {}
    for row in rows:
        by_year.setdefault(row["date"][:4], []).append(row)
    markdown = [
        "# Palladium Magazine — all published posts",
        "",
        f"Total: {len(rows)} posts. Newest first. Generated {verification['run_at']}.",
        "",
    ]
    for year in sorted(by_year, reverse=True):
        markdown.append(f"## {year} ({len(by_year[year])})")
        markdown.append("")
        for row in by_year[year]:
            markdown.append(f"{row['index']}. {row['date']} — {row['title']} ({row['url']})")
        markdown.append("")
    with open(os.path.join(out_dir, "articles.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(markdown))
    with open(os.path.join(out_dir, "verification.json"), "w", encoding="utf-8") as handle:
        json.dump(verification, handle, ensure_ascii=False, indent=2)


def fetch_articles(out_dir: str, delay: float = 0.3, link_check: bool = False) -> list[dict]:
    os.makedirs(out_dir, exist_ok=True)
    client = HttpClient(delay=delay)
    log = []
    verification = {"run_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")}

    rest = probe_rest(client)
    verification["rest_api"] = rest
    rest_ok = rest["posts"]["status"] == 200 and rest["posts"]["json"]
    print(f"REST API available: {rest_ok} (posts endpoint HTTP {rest['posts']['status']})", file=sys.stderr)

    posts: dict[int, dict] = {}
    sources: dict[int, set] = {}
    author_slugs: set[str] = set()

    def add(card: dict, source: str) -> None:
        pid = card["post_id"]
        sources.setdefault(pid, set()).add(source)
        author_slugs.update(card.get("author_slugs", []))
        if pid not in posts or (not posts[pid]["authors"] and card["authors"]):
            posts[pid] = card

    if rest_ok:
        for card in fetch_rest_posts(client):
            add(card, "rest_api")

    print("Crawling main listing...", file=sys.stderr)
    for card in crawl_paginated(client, f"{BASE}/", "main_listing", log):
        add(card, "main_listing")

    cat_urls = [
        f"{BASE}/category/articles/",
        f"{BASE}/category/podcasts/",
        f"{BASE}/category/salons/",
        f"{BASE}/category/film/",
        f"{BASE}/category/uncategorized/",
        f"{BASE}/category/articles/print-editions/",
    ]
    home = client.get(f"{BASE}/")
    for category in sorted(set(re.findall(r"https://www\.palladiummag\.com/category/[a-z0-9/-]+/", home.text))):
        if category not in cat_urls:
            cat_urls.append(category)
    print(f"Crawling {len(cat_urls)} category archives...", file=sys.stderr)
    for category_url in cat_urls:
        for card in crawl_paginated(client, category_url, f"category:{category_url.replace(BASE, '')}", log):
            add(card, "category_archive")

    print("Fetching sitemaps...", file=sys.stderr)
    sitemap = fetch_sitemaps(client)
    known_urls = {p["url"] for p in posts.values()}
    sitemap_only = [u for u in sitemap["post_urls"] if u not in known_urls]
    sitemap_only_resolved = []
    for url in sitemap_only:
        response = client.get(url)
        rec = parse_single(response.text, url) if response.status_code == 200 else None
        if rec:
            add(rec, "sitemap_only")
            sitemap_only_resolved.append({"url": url, "post_id": rec["post_id"], "status": response.status_code})
            author_slugs.update(AUTHOR_RE.findall(response.text))
        else:
            sitemap_only_resolved.append({"url": url, "post_id": None, "status": response.status_code})

    print("Crawling author archives...", file=sys.stderr)
    queue = sorted(author_slugs)
    seen_authors = set()
    author_pages = 0
    while queue:
        slug = queue.pop(0)
        if slug in seen_authors:
            continue
        seen_authors.add(slug)
        page = 1
        while True:
            url = f"{BASE}/author/{slug}/" + ("" if page == 1 else f"page/{page}/")
            response = client.get(url)
            if response.status_code != 200:
                break
            cards = parse_cards(response.text)
            if not cards:
                break
            author_pages += 1
            for card in cards:
                add(card, "author_archive")
            for found in AUTHOR_RE.findall(response.text):
                if found not in seen_authors and found not in queue:
                    queue.append(found)
            page += 1
    log.append({"source": "author_archives", "authors": len(seen_authors), "pages": author_pages})

    final_urls = {p["url"]: pid for pid, p in posts.items()}
    sitemap_missing = []
    for url in sitemap["post_urls"]:
        if url in final_urls:
            continue
        response = client.get(url)
        rec = parse_single(response.text, url) if response.status_code == 200 else None
        if rec and rec["post_id"] in posts:
            continue
        sitemap_missing.append({"url": url, "status": response.status_code})

    feeds = {}
    for name, feed_url in [("sitemap.rss", f"{BASE}/sitemap.rss"), ("feed", f"{BASE}/feed/")]:
        status, links = feed_links(client, feed_url)
        feeds[name] = {
            "status": status,
            "items": len(links),
            "not_in_result": [link for link in links if link not in final_urls],
        }

    link_check_result = None
    if link_check:
        print("Running internal link check...", file=sys.stderr)
        unknown: dict[str, set] = {}
        for pid, post in posts.items():
            response = client.get(post["url"])
            if response.status_code != 200:
                continue
            hrefs = {
                a["href"]
                for a in BeautifulSoup(response.text, "html.parser").find_all("a", href=True)
            }
            for href in hrefs:
                url = norm_url(urljoin(post["url"], html.unescape(href)))
                if POST_URL_RE.match(url) and url not in final_urls:
                    unknown.setdefault(url, set()).add(pid)
        resolved = []
        for url, from_ids in sorted(unknown.items()):
            response = client.get(url)
            target, note = None, ""
            if response.status_code == 200 and "Redirecting..." in response.text:
                match = re.search(r'url=([^"\']+)', response.text)
                target = norm_url(match.group(1)) if match else None
                note = "redirects"
            elif response.status_code == 200:
                rec = parse_single(response.text, url)
                if rec:
                    target = rec["url"]
                    note = f"serves post_id {rec['post_id']}"
                    if rec["post_id"] not in posts:
                        note += " (NOT in result)"
                        add(rec, "internal_link")
            else:
                note = f"HTTP {response.status_code}"
            resolved.append({
                "url": url,
                "linked_from": sorted(from_ids),
                "status": response.status_code,
                "target": target,
                "note": note,
                "target_in_result": (target in final_urls) if target else None,
            })
        link_check_result = {
            "unknown_internal_post_links": resolved,
            "new_posts_found": [x for x in resolved if "NOT in result" in x["note"]],
        }

    ordered = sorted(posts.values(), key=sort_key, reverse=True)
    rows = []
    for index, post in enumerate(ordered, 1):
        rows.append({
            "index": index,
            "date": post["datetime"][:10],
            "title": post["title"],
            "authors": post["authors"],
            "url": post["url"],
            "category": ", ".join(post["categories"]),
            "post_id": post["post_id"],
            "found_in": sorted(sources.get(post["post_id"], [])),
        })

    cats: dict[str, int] = {}
    for row in rows:
        cats[row["category"]] = cats.get(row["category"], 0) + 1
    by_year: dict[str, list] = {}
    for row in rows:
        by_year.setdefault(row["date"][:4], []).append(row)
    verification.update({
        "sources": log,
        "sitemap": {k: v for k, v in sitemap.items() if k != "post_urls"},
        "sitemap_post_urls": len(sitemap["post_urls"]),
        "sitemap_urls_not_in_main_or_category_listings": sitemap_only_resolved,
        "sitemap_urls_missing_from_result": sitemap_missing,
        "feeds": feeds,
        "internal_link_check": link_check_result,
        "total_posts": len(rows),
        "unique_urls": len({r["url"] for r in rows}),
        "earliest": rows[-1]["date"] if rows else None,
        "latest": rows[0]["date"] if rows else None,
        "by_year": {y: len(v) for y, v in sorted(by_year.items(), reverse=True)},
        "by_category": dict(sorted(cats.items(), key=lambda kv: -kv[1])),
        "http_requests": client.requests_made,
    })
    write_outputs(out_dir, rows, verification)
    print(json.dumps({
        k: verification[k] for k in [
            "total_posts", "unique_urls", "earliest", "latest",
            "by_year", "by_category", "sitemap_post_urls",
            "sitemap_urls_missing_from_result", "http_requests",
        ]
    }, ensure_ascii=False, indent=2))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join("data", "palladium"))
    parser.add_argument("--delay", type=float, default=0.3)
    parser.add_argument("--link-check", action="store_true")
    args = parser.parse_args()
    fetch_articles(args.out, delay=args.delay, link_check=args.link_check)


if __name__ == "__main__":
    main()
