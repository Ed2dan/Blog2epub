"""Validate a generated EPUB ZIP/OPF/NCX/NAV/XHTML structure."""
from __future__ import annotations

import collections
import json
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

REQUIRED = [
    "mimetype",
    "META-INF/container.xml",
    "OEBPS/content.opf",
    "OEBPS/toc.ncx",
    "OEBPS/nav.xhtml",
    "OEBPS/style.css",
    "OEBPS/title.xhtml",
]

JUNK_PATTERNS = [
    "<img",
    "<iframe",
    "<script",
    "<style",
    "jp-relatedposts",
    "Leave a comment",
    "comment-form",
    "id=\"comments\"",
    "class=\"comments-area\"",
    "Share this",
    "buy.stripe.com",
    "patron-row",
    "site-header",
    "â€",
    "Ã",
    "\ufffd",
]


def validate_epub(epub_path: str, chapters_meta_path: str | None = None) -> dict[str, Any]:
    if not os.path.isfile(epub_path):
        raise FileNotFoundError(epub_path)

    report: dict[str, Any] = {"epub": epub_path, "errors": [], "warnings": []}
    with zipfile.ZipFile(epub_path) as archive:
        infos = archive.infolist()
        names = archive.namelist()
        report["first_entry"] = infos[0].filename if infos else None
        report["mimetype_stored"] = bool(infos) and infos[0].compress_type == zipfile.ZIP_STORED
        if not infos or infos[0].filename != "mimetype":
            report["errors"].append("first ZIP entry must be mimetype")
        if infos and infos[0].compress_type != zipfile.ZIP_STORED:
            report["errors"].append("mimetype must be stored uncompressed")
        bad = archive.testzip()
        if bad:
            report["errors"].append(f"corrupt ZIP member: {bad}")
        for required in REQUIRED:
            if required not in names:
                report["errors"].append(f"missing {required}")
        if "mimetype" in names:
            mime = archive.read("mimetype")
            report["mimetype"] = mime.decode("ascii", "replace")
            if mime != b"application/epub+zip":
                report["errors"].append("unexpected mimetype content")

        parse_errors = []
        xml_count = 0
        for name in names:
            if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                xml_count += 1
                try:
                    ET.fromstring(archive.read(name))
                except Exception as exc:  # noqa: BLE001 - collect parse failures
                    parse_errors.append((name, str(exc)))
        report["xml_files"] = xml_count
        report["xml_parse_errors"] = parse_errors
        if parse_errors:
            report["errors"].append(f"{len(parse_errors)} XML parse error(s)")

        chapters = [n for n in names if re.match(r"OEBPS/chap_\d+\.xhtml$", n)]
        report["chapters"] = len(chapters)

        if "OEBPS/content.opf" in names:
            opf = ET.fromstring(archive.read("OEBPS/content.opf"))
            ns = {"o": "http://www.idpf.org/2007/opf"}
            hrefs = [item.get("href") for item in opf.findall(".//o:manifest/o:item", ns)]
            missing = [href for href in hrefs if href and f"OEBPS/{href}" not in names]
            report["manifest_items"] = len(hrefs)
            report["manifest_missing"] = missing
            report["spine_items"] = len(opf.findall(".//o:spine/o:itemref", ns))
            if missing:
                report["errors"].append(f"manifest files missing from ZIP: {missing}")
            metadata = opf.find("o:metadata", ns)
            meta = {}
            if metadata is not None:
                for child in metadata:
                    tag = child.tag.split("}")[-1]
                    if child.text:
                        meta[tag] = child.text
            report["metadata"] = meta
            title = meta.get("title") or ""
            if re.search(r"\b(472|604)\b", title):
                report["errors"].append("EPUB title still contains a hardcoded article count")

        nav = archive.read("OEBPS/nav.xhtml").decode("utf-8") if "OEBPS/nav.xhtml" in names else ""
        ncx = archive.read("OEBPS/toc.ncx").decode("utf-8") if "OEBPS/toc.ncx" in names else ""
        report["nav_chapter_links"] = nav.count('<a href="chap_')
        report["ncx_chapter_points"] = len(re.findall(r'id="np-\d+"', ncx))
        report["nav_years"] = re.findall(r"<span>(20\d\d)</span>", nav)
        report["ncx_years"] = re.findall(r"<text>(20\d\d)</text>", ncx)
        if report["nav_chapter_links"] != report["chapters"]:
            report["errors"].append("nav.xhtml chapter link count does not match chapter files")
        if report["ncx_chapter_points"] != report["chapters"]:
            report["errors"].append("toc.ncx chapter point count does not match chapter files")
        if not report["nav_years"]:
            report["errors"].append("nav.xhtml is missing year grouping")

        junk = collections.Counter()
        samples: dict[str, list[str]] = collections.defaultdict(list)
        comment_hits = []
        for name in chapters:
            text = archive.read(name).decode("utf-8")
            lowered = text.lower()
            if "leave a comment" in lowered or 'id="comments"' in lowered or "comment-form" in lowered:
                comment_hits.append(name)
            for pattern in JUNK_PATTERNS:
                if pattern in text:
                    junk[pattern] += 1
                    samples[pattern].append(name)
        report["junk"] = dict(junk)
        report["junk_samples"] = {k: v[:5] for k, v in samples.items()}
        report["comment_hits"] = comment_hits
        if comment_hits:
            report["errors"].append(f"reader comments found in {len(comment_hits)} chapter(s)")
        hard_junk = {k: v for k, v in junk.items() if k in ("<img", "<iframe", "<script", "\ufffd", "Leave a comment")}
        if hard_junk:
            report["errors"].append(f"forbidden markup or encoding artifacts: {hard_junk}")

    if chapters_meta_path and os.path.isfile(chapters_meta_path):
        with open(chapters_meta_path, encoding="utf-8") as handle:
            chapters_meta = json.load(handle)
        words = []
        for item in chapters_meta:
            count = item.get("words", item.get("textlen", 0))
            words.append((count, item.get("index"), item.get("title")))
        words.sort()
        report["shortest"] = words[:12]
        report["total_words"] = sum(w[0] for w in words)
        short = [w for w in words if w[0] < 20]
        if short:
            report["warnings"].append(f"{len(short)} chapter(s) have fewer than 20 words")

    report["ok"] = not report["errors"]
    return report


def print_report(report: dict[str, Any]) -> None:
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report.get("ok"):
        print(f"VALID: {report['epub']} ({report.get('chapters', 0)} chapters)")
    else:
        print(f"INVALID: {report['epub']}")
        for err in report.get("errors", []):
            print(f"  - {err}")
