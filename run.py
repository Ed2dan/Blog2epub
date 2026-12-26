#!/usr/bin/env python3
"""Fetch Palladium Magazine and The Scholar's Stage, then build clean EPUBs."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from common.validate import print_report, validate_epub
from palladium.build import build_epub as build_palladium
from palladium.build import download_html as download_palladium_html
from palladium.fetch import fetch_articles as fetch_palladium
from scholars_stage.build import build_epub as build_scholars_stage
from scholars_stage.fetch import fetch_articles as fetch_scholars_stage

PALLADIUM_EPUB = "Palladium-Magazine-Complete.epub"
SCHOLARS_EPUB = "The-Scholars-Stage-Complete.epub"


def resolve_dir(path: str) -> str:
    return str(Path(path).expanduser().resolve())


def run_palladium(data_dir: str, output_dir: str, force_refetch: bool, delay: float, link_check: bool, validate: bool) -> str:
    site_dir = os.path.join(data_dir, "palladium")
    cache_dir = os.path.join(site_dir, "html_cache")
    output_path = os.path.join(output_dir, PALLADIUM_EPUB)
    os.makedirs(site_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    print("=== Palladium Magazine: discovering articles ===", file=sys.stderr)
    articles = fetch_palladium(site_dir, delay=delay, link_check=link_check)
    print(f"Discovered {len(articles)} Palladium posts", file=sys.stderr)

    print("=== Palladium Magazine: downloading article HTML ===", file=sys.stderr)
    download_palladium_html(articles, cache_dir, force_refetch=force_refetch, delay=delay)

    print("=== Palladium Magazine: building EPUB ===", file=sys.stderr)
    build_palladium(site_dir, output_path, cache_dir=cache_dir)

    if validate:
        report = validate_epub(output_path, os.path.join(site_dir, "epub_chapters.json"))
        print_report(report)
        if not report["ok"]:
            raise SystemExit(1)
    return output_path


def run_scholars_stage(data_dir: str, output_dir: str, delay: float, validate: bool) -> str:
    site_dir = os.path.join(data_dir, "scholars_stage")
    output_path = os.path.join(output_dir, SCHOLARS_EPUB)
    os.makedirs(site_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    print("=== The Scholar's Stage: fetching posts via WordPress REST API ===", file=sys.stderr)
    articles, _posts = fetch_scholars_stage(site_dir, delay=delay)
    print(f"Fetched {len(articles)} Scholar's Stage posts", file=sys.stderr)

    print("=== The Scholar's Stage: building EPUB ===", file=sys.stderr)
    build_scholars_stage(site_dir, output_path)

    if validate:
        report = validate_epub(output_path, os.path.join(site_dir, "epub_build_meta.json"))
        print_report(report)
        if not report["ok"]:
            raise SystemExit(1)
    return output_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Scrape Palladium Magazine and The Scholar's Stage and package each site "
            "into a clean EPUB (article body only, no reader comments)."
        )
    )
    parser.add_argument(
        "--site",
        choices=["all", "palladium", "scholars-stage"],
        default="all",
        help="which site to process (default: all)",
    )
    parser.add_argument("--data-dir", default="data", help="directory for JSON/CSV/HTML cache (default: ./data)")
    parser.add_argument("--output-dir", default="output", help="directory for generated .epub files (default: ./output)")
    parser.add_argument(
        "--force-refetch",
        action="store_true",
        help="re-download Palladium HTML even when a cached copy already exists",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="validate the generated EPUB ZIP/OPF/NCX/NAV/XHTML after building",
    )
    parser.add_argument("--delay", type=float, default=0.3, help="seconds to wait between HTTP requests (default: 0.3)")
    parser.add_argument(
        "--link-check",
        action="store_true",
        help="Palladium only: fetch every post page and look for internal links to unknown posts",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="skip fetching/building and only validate existing EPUB files in --output-dir",
    )
    return parser.parse_args(argv)


def validate_existing(output_dir: str, site: str) -> None:
    targets = []
    if site in ("all", "palladium"):
        targets.append(os.path.join(output_dir, PALLADIUM_EPUB))
    if site in ("all", "scholars-stage"):
        targets.append(os.path.join(output_dir, SCHOLARS_EPUB))
    failed = False
    for path in targets:
        report = validate_epub(path)
        print_report(report)
        failed = failed or not report["ok"]
    if failed:
        raise SystemExit(1)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    data_dir = resolve_dir(args.data_dir)
    output_dir = resolve_dir(args.output_dir)

    if args.validate_only:
        validate_existing(output_dir, args.site)
        return

    built = []
    if args.site in ("all", "palladium"):
        built.append(run_palladium(
            data_dir, output_dir, args.force_refetch, args.delay, args.link_check, args.validate
        ))
    if args.site in ("all", "scholars-stage"):
        built.append(run_scholars_stage(data_dir, output_dir, args.delay, args.validate))

    print("Done. EPUBs:")
    for path in built:
        print(f"  {path}")


if __name__ == "__main__":
    main()
