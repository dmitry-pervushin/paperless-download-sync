"""Read the former SQLite catalog once; never create or modify a database."""
from __future__ import annotations

import json
from pathlib import Path

from paperless_import_common.manifest import DownloadedDocument


def migrate_catalog(path: Path, archive) -> None:
    if not path.is_file() or archive.metadata.get("legacy_catalog_migrated"):
        return
    # Import lazily: current installations only need JSON manifests.
    import sqlite3
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        connection.row_factory = sqlite3.Row
        migrated_sources = {}
        for row in connection.execute("SELECT * FROM artifacts ORDER BY downloaded_at,path"):
            candidate = json.loads(row["metadata"])
            created = candidate["created"]
            document = DownloadedDocument(
                row["path"], row["sha256"], "https://client.schwab.com/retail/accounts/statements/",
                candidate["title"], int(created[:4]) if created else None, row["downloaded_at"], created,
            )
            archive.documents.setdefault(document.sha256, document)
            # Old JSON used PDF paths as keys; the database used source IDs.
            archive.sources.pop(row["path"], None)
            migrated_sources[row["source_key"]] = {**candidate, "sha256": document.sha256, "path": document.path}
        for key, metadata in migrated_sources.items():
            archive.sources.setdefault(key, metadata)
    finally:
        connection.close()
    archive.metadata["legacy_catalog_migrated"] = True
