from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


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


@dataclass(frozen=True)
class DownloadedDocument:
    path: str
    sha256: str
    source_url: str
    title: str
    year: int | None
    downloaded_at: str

    @property
    def import_title(self) -> str:
        return clean_document_title(self.title)

    @property
    def import_created(self) -> str | None:
        return document_date_from_title(self.title)

    @classmethod
    def create(
        cls,
        path: Path,
        sha256: str,
        source_url: str,
        title: str,
        year: int | None,
    ) -> "DownloadedDocument":
        return cls(
            path=str(path.resolve()),
            sha256=sha256,
            source_url=source_url,
            title=source_document_title(title),
            year=year,
            downloaded_at=datetime.now(timezone.utc).isoformat(),
        )


def load_download_manifest(path: Path) -> list[DownloadedDocument]:
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [DownloadedDocument(**item) for item in raw.get("documents", [])]


def write_download_manifest(
    path: Path, documents: list[DownloadedDocument]
) -> None:
    payload: dict[str, Any] = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "documents": [asdict(document) for document in documents],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
