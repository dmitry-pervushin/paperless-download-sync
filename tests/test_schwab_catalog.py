import json
from pathlib import Path

import pikepdf
import pytest

from paperless_import_common.manifest import load_download_manifest
from schwab_documents.catalog import Candidate, Catalog
from schwab_documents.cli import checked_manifest


def pdf(path, pages=1):
    with pikepdf.new() as document:
        for _ in range(pages):
            document.add_blank_page()
        document.save(path)
    return path


def test_repeated_download_and_corrections_preserve_versions(tmp_path):
    candidate = Candidate("Equity - EXAMPLE", "Statement (Corrected)", "2026-03-04", "one")
    directory = tmp_path / "downloads"
    with Catalog(tmp_path / "catalog.sqlite3", directory) as catalog:
        original = pdf(tmp_path / "first.part")
        original_bytes = original.read_bytes()
        assert catalog.store(candidate, original)
        duplicate = tmp_path / "same.part"
        duplicate.write_bytes(original_bytes)
        assert not catalog.store(candidate, duplicate)
        assert catalog.store(candidate, pdf(tmp_path / "corrected.part", pages=2))
        payload = catalog.checkpoint(complete=True)
        assert len(payload["documents"]) == 2
        documents = load_download_manifest(directory / "manifest.json")
        assert {document.created for document in documents} == {"2026-03-04"}
        assert documents[0].import_title == "Statement (Corrected)"
        assert catalog.verify() == {"files": 2, "invalid": []}
        assert Path(documents[0].path).read_bytes() == original_bytes


def test_html_and_partial_manifest_cannot_be_imported(tmp_path):
    with Catalog(tmp_path / "catalog.sqlite3", tmp_path / "downloads") as catalog:
        invalid = tmp_path / "not-pdf.part"
        invalid.write_text("<html>Log in</html>")
        with pytest.raises(ValueError, match="not a PDF"):
            catalog.store(Candidate("Equity", "Statement", None, "one"), invalid)
        catalog.checkpoint()
        with pytest.raises(RuntimeError, match="incomplete"):
            checked_manifest(tmp_path / "downloads/manifest.incomplete.json")


def test_lost_original_is_detected_before_any_import(tmp_path):
    with Catalog(tmp_path / "catalog.sqlite3", tmp_path / "downloads") as catalog:
        catalog.store(Candidate("Equity", "Statement", "2026-01-01", "one"), pdf(tmp_path / "one.part"))
        payload = catalog.checkpoint(complete=True)
        Path(payload["documents"][0]["path"]).unlink()
        with pytest.raises(RuntimeError, match="missing or changed"):
            checked_manifest(tmp_path / "downloads/manifest.json")
