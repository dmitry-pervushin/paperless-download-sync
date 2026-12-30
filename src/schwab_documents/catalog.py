from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import pikepdf

from paperless_import_common.files import sha256_file
from paperless_import_common.manifest import DownloadedDocument

SOURCE_URL = "https://client.schwab.com/retail/accounts/statements/"


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            json.dump(payload, out, ensure_ascii=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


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
        # A month or the last account digits alone can never identify a document.
        identity = [self.account_key, self.source_id] if self.source_id else [
            self.account_key, self.title, self.created, self.category, self.status,
        ]
        return sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


class Catalog:
    def __init__(self, path: Path, download_dir: Path):
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.download_dir = download_dir
        self.db = sqlite3.connect(path)
        os.chmod(path, 0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS documents (
                source_key TEXT PRIMARY KEY, metadata TEXT NOT NULL, last_seen TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS artifacts (
                source_key TEXT NOT NULL, sha256 TEXT NOT NULL, path TEXT NOT NULL,
                metadata TEXT NOT NULL, downloaded_at TEXT NOT NULL,
                PRIMARY KEY (source_key, sha256)
            );
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
                mode TEXT NOT NULL, state TEXT NOT NULL, detail TEXT NOT NULL
            );
        """)
        self.db.commit()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def start(self, mode: str, scope: dict) -> int:
        cursor = self.db.execute(
            "INSERT INTO runs (started_at,mode,state,detail) VALUES (?,?,?,?)",
            (now(), mode, "running", json.dumps(scope)),
        )
        self.db.commit()
        return cursor.lastrowid

    def finish(self, run_id: int, state: str, detail: dict) -> None:
        self.db.execute("UPDATE runs SET finished_at=?,state=?,detail=? WHERE id=?",
                        (now(), state, json.dumps(detail), run_id))
        self.db.commit()

    def observe(self, candidate: Candidate) -> None:
        self.db.execute(
            "INSERT INTO documents VALUES (?,?,?) ON CONFLICT(source_key) DO UPDATE SET metadata=excluded.metadata,last_seen=excluded.last_seen",
            (candidate.key, json.dumps(asdict(candidate)), now()),
        )
        self.db.commit()

    def store(self, candidate: Candidate, temporary: Path) -> bool:
        if not temporary.read_bytes()[:1024].lstrip().startswith(b"%PDF-"):
            raise ValueError("Download is not a PDF")
        with pikepdf.open(temporary) as pdf:
            if not len(pdf.pages):
                raise ValueError("Downloaded PDF has no pages")
        digest = sha256_file(temporary)
        account = sha256(candidate.account_key.encode()).hexdigest()[:16]
        directory = self.download_dir / account / (candidate.created or "undated")[:4]
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        # Full content hash prevents overwriting corrections or colliding source records.
        target = directory / f"{candidate.created or 'undated'}_{candidate.key[:16]}_{digest}.pdf"
        if target.exists():
            if sha256_file(target) != digest:
                raise ValueError("Local archive file has unexpected contents")
        else:
            # Temporary files used by the downloader live on the archive filesystem.
            os.chmod(temporary, 0o600)
            temporary.replace(target)
        self.observe(candidate)
        cursor = self.db.execute("INSERT OR IGNORE INTO artifacts VALUES (?,?,?,?,?)", (
            candidate.key, digest, str(target.resolve()), json.dumps(asdict(candidate)), now(),
        ))
        # Reconcile a renamed file after a crash before this commit on the next visit.
        self.db.commit()
        return bool(cursor.rowcount)

    def export(self, complete: bool, *, path: Path | None = None, download_run: dict | None = None) -> dict:
        documents = []
        sources = {}
        for row in self.db.execute("SELECT * FROM artifacts ORDER BY downloaded_at,path"):
            candidate = json.loads(row["metadata"])
            created = candidate["created"]
            document = DownloadedDocument(
                path=row["path"], sha256=row["sha256"], source_url=SOURCE_URL,
                title=candidate["title"], created=created,
                year=int(created[:4]) if created else None, downloaded_at=row["downloaded_at"],
            )
            documents.append(asdict(document))
            sources[row["path"]] = candidate
        payload = {"version": 2, "generated_at": now(), "complete": complete,
                   "documents": documents, "sources": sources}
        if download_run is not None:
            payload["download_run"] = download_run
        atomic_json(path or self.download_dir / "manifest.json", payload)
        return payload

    def verify(self) -> dict:
        errors = []
        count = 0
        for row in self.db.execute("SELECT path,sha256 FROM artifacts"):
            count += 1
            path = Path(row["path"])
            if not path.is_file() or sha256_file(path) != row["sha256"]:
                errors.append(str(path))
        return {"files": count, "invalid": errors}

    def status(self) -> dict:
        row = self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        return {"documents": self.db.execute("SELECT count(*) FROM documents").fetchone()[0],
                "artifacts": self.db.execute("SELECT count(*) FROM artifacts").fetchone()[0],
                "last_run": dict(row) if row else None}
