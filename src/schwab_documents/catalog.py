"""Schwab metadata adapter for the common JSON archive; no database persistence."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from paperless_import_common.archive import DocumentArchive

from .legacy import migrate_catalog

SOURCE_URL = "https://client.schwab.com/retail/accounts/statements/"


@dataclass(frozen=True)
class Candidate:
    account_key: str
    title: str
    created: str | None
    source_id: str = ""
    category: str = ""
    status: str = "available"

    @property
    def key(self) -> str:
        identity = [self.account_key, self.source_id] if self.source_id else [
            self.account_key, self.title, self.created, self.category, self.status,
        ]
        return sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


class Catalog(DocumentArchive):
    """Keep the former adapter API and import existing catalog records read-only."""
    def __init__(self, path: Path, download_dir: Path, *, report_path: Path | None = None):
        super().__init__(download_dir, "schwab")
        self.report_path = report_path or path.parent / "download-report.json"
        migrate_catalog(path, self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def store(self, candidate: Candidate, temporary: Path) -> bool:
        _, new = super().store(
            temporary.read_bytes(), source_key=candidate.key, account_key=candidate.account_key,
            title=candidate.title, source_url=SOURCE_URL, created=candidate.created,
            year=int(candidate.created[:4]) if candidate.created else None, metadata=asdict(candidate),
        )
        return new

    def status(self) -> dict:
        return super().status(self.report_path)
