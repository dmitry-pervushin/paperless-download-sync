from __future__ import annotations
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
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

def load_download_manifest(path: Path) -> list[DownloadedDocument]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [DownloadedDocument(**item) for item in payload.get("documents", [])]


def write_download_manifest(path: Path, documents, **metadata) -> None:
    from .state import atomic_json
    atomic_json(path, {**metadata, "version": 1,
                      "generated_at": datetime.now(timezone.utc).isoformat(),
                      "documents": [asdict(item) for item in documents]})


def checked_download_manifest(path: Path) -> list[DownloadedDocument]:
    from .files import sha256_file
    if not path.exists():
        raise RuntimeError("No completed download archive; run download first")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("complete") is not True:
        raise RuntimeError("The download archive is incomplete; finish download before importing")
    documents = load_download_manifest(path)
    for document in documents:
        source = Path(document.path)
        if not source.is_file() or sha256_file(source) != document.sha256:
            raise RuntimeError("An archived PDF is missing or changed; download it again before importing")
    return documents
