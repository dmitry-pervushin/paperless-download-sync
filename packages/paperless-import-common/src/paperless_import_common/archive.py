"""Content-addressed originals and resumable snapshots shared by all sources."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
from pathlib import Path

from .files import sha256_file
from .manifest import (DownloadedDocument, documents_from_manifest, invalid_documents,
                       validate_documents, write_download_manifest)


class DocumentArchive:
    def __init__(self, directory: Path, source: str, *, document_type=DownloadedDocument):
        self.directory, self.source = directory, source
        self.document_type = document_type
        self.manifest = directory / "manifest.json"
        self.incomplete = directory / "manifest.incomplete.json"
        self.documents: dict[str, DownloadedDocument] = {}
        self.sources: dict[str, dict] = {}
        self.metadata: dict = {}
        self._normalized_hashes: dict[str, str] = {}
        last_complete = ""
        for path in (self.manifest, self.incomplete):
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("source") not in (None, source):
                raise ValueError("Download directory belongs to another source")
            if path == self.incomplete and data.get("generated_at", "") < last_complete:
                continue
            if path == self.manifest:
                last_complete = data.get("generated_at", "")
            self.metadata.update(data.get("metadata", {}))
            self.sources.update(data.get("sources", {}))
            # Keep damaged/missing records: dropping them would conceal data loss.
            for item in documents_from_manifest(data, document_type=document_type):
                self.documents[item.sha256] = item

    def _normalized_match(self, content: bytes) -> tuple[str | None, str]:
        """Compare temporary normalized copies; retain original bytes and hashes."""
        from .pdf_normalize import normalize_pdf

        with tempfile.TemporaryDirectory(prefix="paperless-compare-") as temporary:
            directory = Path(temporary)
            incoming = directory / "incoming.pdf"
            incoming.write_bytes(content)
            normalized = directory / "normalized.pdf"
            digest = normalize_pdf(incoming, normalized).sha256
            for raw_hash, document in self.documents.items():
                if raw_hash not in self._normalized_hashes:
                    if invalid_documents([document]):
                        # Keep damaged history in the manifest; publication will
                        # reject it. It cannot prove a downloaded copy redundant.
                        continue
                    self._normalized_hashes[raw_hash] = normalize_pdf(
                        Path(document.path), normalized,
                    ).sha256
                if self._normalized_hashes[raw_hash] == digest:
                    validate_documents([document])
                    return raw_hash, digest
        return None, digest

    def store(self, content: bytes, *, source_key: str, title: str, source_url: str,
              year: int | None = None, created: str | None = None,
              account_key: str = "", metadata: dict | None = None,
              filename: str | None = None) -> tuple[DownloadedDocument, bool]:
        import pikepdf
        if not content[:1024].lstrip().startswith(b"%PDF-"):
            raise ValueError("Downloaded document is not a PDF")
        with pikepdf.open(io.BytesIO(content)) as pdf:
            if not len(pdf.pages):
                raise ValueError("Downloaded PDF has no pages")
        digest = hashlib.sha256(content).hexdigest()
        new = digest not in self.documents
        normalized_hash = None
        if new:
            matched_hash, normalized_hash = self._normalized_match(content)
            if matched_hash is not None:
                digest, new = matched_hash, False
        if not new:
            target = Path(self.documents[digest].path)
        elif filename is not None:
            from .files import unique_path
            if Path(filename).name != filename:
                raise ValueError("Archive filename must not contain a directory")
            target = unique_path(self.directory, filename, digest)
        else:
            account = hashlib.sha256(account_key.encode()).hexdigest()[:16]
            identity = hashlib.sha256(source_key.encode()).hexdigest()[:16]
            target = self.directory / account / str(year or "undated") / f"{created or year or 'undated'}_{identity}_{digest}.pdf"
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if target.exists() and sha256_file(target) != digest:
            raise RuntimeError("An archived PDF has unexpected contents")
        if not target.exists():
            with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".part", delete=False) as handle:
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
        if new:
            self.documents[digest] = self.document_type.create(target, digest, source_url, title, year, created)
        if normalized_hash is not None:
            self._normalized_hashes[digest] = normalized_hash
        document = self.documents[digest]
        self.sources[source_key] = {**(metadata or {}), "sha256": digest, "path": document.path}
        self.checkpoint()
        return document, new

    def checkpoint(self, *, complete: bool = False, scope: dict | None = None,
                   path: Path | None = None, **metadata) -> dict:
        if complete:
            validate_documents(self.documents.values())
        payload = write_download_manifest(path or (self.manifest if complete else self.incomplete),
                                          list(self.documents.values()), complete=complete,
                                          source=self.source, sources=self.sources, metadata=self.metadata,
                                          scope=scope or {}, **metadata)
        if complete:
            self.incomplete.unlink(missing_ok=True)
        return payload

    def verify(self) -> dict:
        return {"files": len(self.documents), "invalid": invalid_documents(self.documents.values())}

    def status(self, report_path: Path | None = None) -> dict:
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path and report_path.is_file() else None
        return {"documents": len(self.sources), "artifacts": len(self.documents), "last_run": report}
