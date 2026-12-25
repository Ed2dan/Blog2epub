"""Shared EPUB ZIP helpers and date-range formatting."""
from __future__ import annotations

import datetime
import os
import uuid
import zipfile
from typing import Iterable, Sequence

MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def fmt_date(iso_date: str) -> str:
    year, month, day = map(int, iso_date.split("-")[:3])
    return f"{MONTHS[month - 1]} {day}, {year}"


def year_span(dates: Sequence[str]) -> str:
    years = sorted({d[:4] for d in dates if d})
    if not years:
        return ""
    if years[0] == years[-1]:
        return years[0]
    return f"{years[0]}–{years[-1]}"


def book_title(name: str, dates: Sequence[str]) -> str:
    span = year_span(dates)
    if span:
        return f"{name}: Complete Archive ({span})"
    return f"{name}: Complete Archive"


def utc_modified() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def stable_uuid(seed: str) -> str:
    return "urn:uuid:" + str(uuid.uuid5(uuid.NAMESPACE_URL, seed))


CONTAINER_XML = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles>
<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
</rootfiles>
</container>
"""


def write_epub(path: str, files: Iterable[tuple[str, str | bytes]]) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            zipfile.ZipInfo("mimetype"),
            "application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        archive.writestr("META-INF/container.xml", CONTAINER_XML, compress_type=zipfile.ZIP_DEFLATED)
        for name, content in files:
            archive.writestr(name, content, compress_type=zipfile.ZIP_DEFLATED)
