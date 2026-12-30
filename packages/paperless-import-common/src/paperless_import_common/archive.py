"""Content-addressed original PDFs and resumable manifest snapshots."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

from .files import sha256_file
from .manifest import DownloadedDocument, load_download_manifest, write_download_manifest


class DocumentArchive:
    def __init__(self, directory: Path, source: str):
        self.directory, self.source = directory, source
        self.manifest = directory / "manifest.json"
        self.incomplete = directory / "manifest.incomplete.json"
        self.documents: dict[str, DownloadedDocument] = {}
        self.sources: dict[str, dict] = {}
        last_complete = ""
        for path in (self.manifest, self.incomplete):
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("source") != source:
                raise ValueError("Download directory belongs to another source")
            if path == self.incomplete and data.get("generated_at", "") < last_complete:
                continue
            if path == self.manifest:
                last_complete = data.get("generated_at", "")
            self.sources.update(data.get("sources", {}))
            for item in load_download_manifest(path):
                if Path(item.path).is_file() and sha256_file(Path(item.path)) == item.sha256:
                    self.documents[item.sha256] = item

    def store(self, content: bytes, *, source_key: str, title: str, source_url: str,
              year: int | None = None, created: str | None = None,
              account_key: str = "", metadata: dict | None = None) -> tuple[DownloadedDocument, bool]:
        import pikepdf
        if not content[:1024].lstrip().startswith(b"%PDF-"):
            raise ValueError("Downloaded document is not a PDF")
        with pikepdf.open(io.BytesIO(content)) as pdf:
            if not len(pdf.pages):
                raise ValueError("Downloaded PDF has no pages")
        digest = hashlib.sha256(content).hexdigest()
        new = digest not in self.documents
        if new:
            account = hashlib.sha256(account_key.encode()).hexdigest()[:16]
            identity = hashlib.sha256(source_key.encode()).hexdigest()[:16]
            directory = self.directory / account / str(year or "undated")
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            target = directory / f"{created or year or 'undated'}_{identity}_{digest}.pdf"
            if target.exists() and sha256_file(target) != digest:
                raise RuntimeError("An archived PDF has unexpected contents")
            if not target.exists():
                with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as handle:
                    temporary = Path(handle.name)
                    try:
                        handle.write(content)
                        handle.flush()
                        os.fsync(handle.fileno())
                    except BaseException:
                        temporary.unlink(missing_ok=True)
                        raise
                try:
                    temporary.replace(target)
                finally:
                    temporary.unlink(missing_ok=True)
            self.documents[digest] = DownloadedDocument.create(target, digest, source_url, title, year, created)
        document = self.documents[digest]
        self.sources[source_key] = {**(metadata or {}), "sha256": digest, "path": document.path}
        self.checkpoint()
        return document, new

    def checkpoint(self, *, complete: bool = False, scope: dict | None = None) -> None:
        write_download_manifest(self.manifest if complete else self.incomplete,
                                list(self.documents.values()), complete=complete,
                                source=self.source, sources=self.sources, scope=scope or {})
        if complete:
            self.incomplete.unlink(missing_ok=True)
