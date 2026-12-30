from __future__ import annotations

import re
from datetime import date
from paperless_import_common.manifest import (
    DownloadedDocument as CommonDocument,
    load_download_manifest as _load_manifest,
    write_download_manifest as _write_manifest,
)


DOCUMENT_DATE_RE = re.compile(
    r"\(\s*le\s+(\d{1,2})/(\d{1,2})/(\d{4})"
    r"(?:\s*,?\s*[àa]\s*\d{1,2}:\d{2})?\s*\)",
    re.IGNORECASE,
)
FILENAME_DOCUMENT_DATE_RE = re.compile(
    r"(?:^|_)le_(\d{1,2})_(\d{1,2})_(\d{4})(?:_|\.|$)",
    re.IGNORECASE,
)


def document_date_details(value: str) -> tuple[str | None, str | None]:
    match = DOCUMENT_DATE_RE.search(value)
    if not match:
        return None, None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day).isoformat(), match.group(0)
    except ValueError:
        return None, match.group(0)


def document_date_from_title(value: str) -> str | None:
    return document_date_details(value)[0]


def source_document_title(value: str) -> str:
    value = value.replace("\xa0", " ")
    value = re.sub(
        r'^\s*[«"]?\s*Visualiser(?:\s+PDF)?(?=\s|[»"]|$)\s*[»"]?\s*',
        "",
        value,
        flags=re.IGNORECASE,
    )
    value = re.sub(
        r"\s*\(\s*nouvelle\s+fenêtre\s*\)\s*",
        " ",
        value,
        flags=re.IGNORECASE,
    )
    return " ".join(value.split()).strip() or "Document fiscal"


def clean_document_title(value: str) -> str:
    value = source_document_title(value)
    previous = None
    while value != previous:
        previous = value
        value = re.sub(r"\s*\([^()]*\)", "", value)
    return " ".join(value.split()).strip() or "Document fiscal"


def document_date_from_filename(value: str) -> tuple[str | None, str | None]:
    match = FILENAME_DOCUMENT_DATE_RE.search(value)
    if not match:
        return None, None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day).isoformat(), match.group(0)
    except ValueError:
        return None, match.group(0)


class DownloadedDocument(CommonDocument):
    @property
    def import_title(self) -> str:
        return clean_document_title(self.title)

    @property
    def import_created(self) -> str | None:
        return self.created or document_date_from_title(self.title)

    @classmethod
    def create(cls, path, sha256, source_url, title, year=None, created=None):
        return super().create(path, sha256, source_url, source_document_title(title), year, created)


def load_download_manifest(path):
    return _load_manifest(path, document_type=DownloadedDocument)


def write_download_manifest(path, documents):
    return _write_manifest(path, documents, complete=True, source="impots_particuliers")
