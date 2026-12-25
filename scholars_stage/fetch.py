#!/usr/bin/env python3
"""Collect every published article on The Scholar's Stage.

Primary source: WordPress REST API (/wp-json/wp/v2/posts), paginated and
verified against the X-WP-Total / X-WP-TotalPages headers. The same requests
also store content.rendered so the EPUB builder never has to scrape HTML pages
and never includes reader comments.

Cross-checks: Jetpack sitemap, the site's Full Index page, and the WordPress
pages endpoint.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter, OrderedDict

from common.http import HttpClient

BASE = "https://scholars-stage.org"
FULL_INDEX_URL = BASE + "/scholars-stage-read-more/"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120 Safari/537.36"
)


def clean_title(rendered: str) -> str:
    text = html.unescape(rendered or "")
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def norm_url(url: str) -> str:
    url = html.unescape(url.strip())
    url = url.split("#")[0].split("?")[0]
    url = url.replace("http://", "https://").replace("://www.", "://")
    return url.rstrip("/") + "/"


def fetch_rest_collection(client: HttpClient, rest_base: str, pause: float = 3.0):
    items, page, total, pages = [], 1, None, None
    while True:
        url = f"{BASE}/wp-json/wp/v2/{rest_base}?per_page=100&page={page}&orderby=date&order=desc"
        response = client.get(url)
        if response.status_code == 400 and page > 1:
            break
        if response.status_code != 200:
            raise RuntimeError(f"{url} -> HTTP {response.status_code}")
        headers = {k.lower(): v for k, v in response.headers.items()}
        if page == 1:
            total = int(headers.get("x-wp-total", -1))
            pages = int(headers.get("x-wp-totalpages", -1))
        batch = response.json()
        if not batch:
            break
        items.extend(batch)
        if pages is not None and page >= pages:
            break
        page += 1
        if pause:
            time.sleep(pause)
    return items, total, pages


def fetch_sitemap_urls(client: HttpClient):
    response = client.get(BASE + "/sitemap.xml")
    if response.status_code != 200:
        return None, []
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring(response.content)
    children = [e.text.strip() for e in root.findall(".//s:sitemap/s:loc", ns) if e.text]
    urls = []
    if root.tag.endswith("sitemapindex"):
        for child in children:
            if "image-sitemap" in child or "video-sitemap" in child or "news-sitemap" in child:
                continue
            time.sleep(1)
            sub = client.get(child)
            if sub.status_code == 200:
                parsed = ET.fromstring(sub.content)
                urls += [e.text.strip() for e in parsed.findall(".//s:url/s:loc", ns) if e.text]
    else:
        urls = [e.text.strip() for e in root.findall(".//s:url/s:loc", ns) if e.text]
    return children, urls


def fetch_full_index_links(client: HttpClient):
    response = client.get(FULL_INDEX_URL)
    if response.status_code != 200:
        return None
    match = re.search(r'<div class="entry-content[^"]*"[^>]*>(.*?)<footer', response.text, re.S)
    content = match.group(1) if match else response.text
    return [html.unescape(h) for h in re.findall(r'href="([^"]+)"', content)]


def fetch_articles(out_dir: str, delay: float = 0.3, rest_pause: float = 3.0) -> tuple[list[dict], list[dict]]:
    os.makedirs(out_dir, exist_ok=True)
    client = HttpClient(user_agent=UA, delay=delay)
    report = OrderedDict()

    types_response = client.get(BASE + "/wp-json/wp/v2/types")
    types = types_response.json() if types_response.status_code == 200 else {}
    report["post_types"] = sorted(types.keys()) if isinstance(types, dict) else []

    print("Fetching Scholar's Stage posts via REST API...", file=sys.stderr)
    posts, total, pages = fetch_rest_collection(client, "posts", pause=rest_pause)
    report["rest_x_wp_total"] = total
    report["rest_x_wp_totalpages"] = pages
    report["rest_posts_fetched"] = len(posts)
    ids = [p["id"] for p in posts]
    report["rest_unique_ids"] = len(set(ids))
    report["rest_statuses"] = dict(Counter(p.get("status") for p in posts))

    posts = [p for p in posts if p.get("status", "publish") == "publish"]
    posts.sort(key=lambda p: (p["date"], p["id"]), reverse=True)

    articles = []
    slim_posts = []
    for index, post in enumerate(posts, 1):
        articles.append(OrderedDict(
            index=index,
            date=post["date"][:10],
            title=clean_title(post["title"]["rendered"]),
            url=post["link"],
            id=post["id"],
        ))
        slim_posts.append({
            "id": post["id"],
            "date": post["date"],
            "modified": post.get("modified"),
            "link": post["link"],
            "status": post.get("status"),
            "title": post.get("title"),
            "content": post.get("content"),
        })
    post_urls = {norm_url(a["url"]) for a in articles}

    time.sleep(2)
    pages_items, pages_total, _ = fetch_rest_collection(client, "pages", pause=rest_pause)
    report["rest_pages_total"] = pages_total
    report["pages"] = [
        {"date": p["date"][:10], "title": clean_title(p["title"]["rendered"]), "url": p["link"]}
        for p in pages_items
    ]

    time.sleep(2)
    children, sitemap_urls = fetch_sitemap_urls(client)
    sitemap = {norm_url(u) for u in sitemap_urls}
    page_urls = {norm_url(p["link"]) for p in pages_items} | {BASE + "/"}
    report["sitemap_children"] = children
    report["sitemap_urls"] = len(sitemap)
    report["posts_missing_from_sitemap"] = sorted(post_urls - sitemap)
    report["sitemap_urls_not_posts_or_pages"] = sorted(sitemap - post_urls - page_urls)

    time.sleep(2)
    full_index_links = fetch_full_index_links(client)
    if full_index_links is not None:
        internal = {norm_url(u) for u in full_index_links if "scholars-stage.org" in u}
        external = [u for u in full_index_links if "scholars-stage.org" not in u]
        report["full_index_internal_links"] = len(internal)
        report["full_index_links_matching_posts"] = len(internal & post_urls)
        report["full_index_internal_links_not_posts"] = sorted(internal - post_urls - page_urls)
        report["full_index_external_links"] = len(external)
        report["posts_not_in_full_index"] = len(post_urls - internal)

    with open(os.path.join(out_dir, "articles.json"), "w", encoding="utf-8") as handle:
        json.dump(articles, handle, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "posts.json"), "w", encoding="utf-8") as handle:
        json.dump(slim_posts, handle, ensure_ascii=False)
    with open(os.path.join(out_dir, "articles.csv"), "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["index", "date", "title", "url"])
        for article in articles:
            writer.writerow([article["index"], article["date"], article["title"], article["url"]])

    by_year = OrderedDict()
    for article in articles:
        by_year.setdefault(article["date"][:4], []).append(article)
    lines = [
        "# The Scholar's Stage — all articles",
        "",
        f"{len(articles)} articles, {articles[-1]['date']} to {articles[0]['date']} (newest first)."
        if articles else "0 articles.",
        "",
    ]
    for year, items in by_year.items():
        lines += [f"## {year} ({len(items)})", ""]
        for article in items:
            lines.append(f"{article['index']}. {article['date']} — {article['title']} ({article['url']})")
        lines.append("")
    with open(os.path.join(out_dir, "articles.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines))

    report["articles_written"] = len(articles)
    report["earliest"] = articles[-1]["date"] if articles else None
    report["latest"] = articles[0]["date"] if articles else None
    report["by_year"] = {y: len(v) for y, v in by_year.items()}
    report["http_requests"] = client.requests_made
    with open(os.path.join(out_dir, "verification.json"), "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return articles, slim_posts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--outdir", default=os.path.join("data", "scholars_stage"))
    parser.add_argument("--delay", type=float, default=0.3)
    args = parser.parse_args()
    fetch_articles(args.outdir, delay=args.delay)


if __name__ == "__main__":
    main()
