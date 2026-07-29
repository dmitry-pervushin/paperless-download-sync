from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class DownloadedDocument:
    path: str
    sha256: str
    source_url: str
    title: str
    year: int | None
    downloaded_at: str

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
            title=title,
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
