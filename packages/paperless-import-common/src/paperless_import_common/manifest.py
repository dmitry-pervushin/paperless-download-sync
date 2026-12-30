"""One manifest format and integrity check for all document sources."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from .files import sha256_file
from .state import atomic_json


@dataclass(frozen=True)
class DownloadedDocument:
    path: str
    sha256: str
    source_url: str
    title: str
    year: int | None
    downloaded_at: str
    created: str | None = None

    @classmethod
    def create(cls, path: Path, sha256: str, source_url: str, title: str,
               year: int | None = None, created: str | None = None):
        return cls(str(path.resolve()), sha256, source_url, title, year,
                   datetime.now(timezone.utc).isoformat(), created)

    @property
    def import_title(self) -> str:
        return self.title

    @property
    def import_created(self) -> str | None:
        return self.created


def documents_from_manifest(payload: dict, *, document_type=DownloadedDocument) -> list[DownloadedDocument]:
    return [document_type(**item) for item in payload["documents"]]


def load_download_manifest(path: Path, *, document_type=DownloadedDocument) -> list[DownloadedDocument]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return documents_from_manifest(payload, document_type=document_type)


def write_download_manifest(path: Path, documents, **metadata) -> dict:
    payload = {**metadata, "version": 2,
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "documents": [asdict(item) for item in documents]}
    atomic_json(path, payload)
    return payload


def invalid_documents(documents) -> list[str]:
    return [item.path for item in documents
            if not Path(item.path).is_file() or sha256_file(Path(item.path)) != item.sha256]


def validate_documents(documents) -> None:
    invalid = invalid_documents(documents)
    if invalid:
        raise RuntimeError(f"An archived PDF is missing or changed: {invalid[0]}; download it again before importing")


def checked_download_manifest(path: Path, *, document_type=DownloadedDocument,
                              allow_legacy: bool = False, source: str | None = None) -> list[DownloadedDocument]:
    if not path.exists():
        raise RuntimeError("No completed download archive; run download first")
    payload = json.loads(path.read_text(encoding="utf-8"))
    legacy = allow_legacy and payload.get("version") == 1 and "complete" not in payload
    if payload.get("complete") is not True and not legacy:
        raise RuntimeError("The download archive is incomplete; finish download before importing")
    if source and payload.get("source") not in (None, source):
        raise ValueError("Download directory belongs to another source")
    documents = documents_from_manifest(payload, document_type=document_type)
    validate_documents(documents)
    if legacy:
        print("Legacy manifest: PDF hashes verified; download completeness was not recorded. Run download to update it.")
    return documents
