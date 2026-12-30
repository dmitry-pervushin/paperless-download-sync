from __future__ import annotations
import json
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class DownloadedDocument:
    path: str
    sha256: str
    source_url: str
    title: str
    year: int | None
    downloaded_at: str
    created: str | None = None

    @property
    def import_title(self) -> str:
        return self.title

    @property
    def import_created(self) -> str | None:
        return self.created

def load_download_manifest(path: Path) -> list[DownloadedDocument]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [DownloadedDocument(**item) for item in payload.get("documents", [])]
