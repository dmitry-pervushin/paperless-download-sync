import hashlib
from pathlib import Path

import pikepdf

from impots_paperless.pdf_normalize import (
    candidate_document_groups,
    normalize_document_text,
    normalize_pdf,
    normalized_pdf_copy,
)


def _write_pdf_with_service_data(path: Path, marker: str) -> None:
    with pikepdf.new() as document:
        page = document.add_blank_page(page_size=(200, 300))
        document.docinfo["/CreationDate"] = f"D:20260{marker}01000000Z"
        document.docinfo["/Producer"] = f"producer-{marker}"
        page.obj["/PieceInfo"] = pikepdf.Dictionary(
            Private=pikepdf.Dictionary(LastModified=f"D:20260{marker}01000000Z")
        )
        document.save(path)


def test_normalization_removes_service_data_and_is_deterministic(tmp_path: Path):
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    first_normalized = tmp_path / "first-normalized.pdf"
    second_normalized = tmp_path / "second-normalized.pdf"
    _write_pdf_with_service_data(first, "1")
    _write_pdf_with_service_data(second, "2")

    assert hashlib.sha256(first.read_bytes()).digest() != hashlib.sha256(
        second.read_bytes()
    ).digest()
    first_result = normalize_pdf(first, first_normalized)
    second_result = normalize_pdf(second, second_normalized)

    assert first_result.sha256 == second_result.sha256
    assert first_result.page_count == second_result.page_count == 1
    with pikepdf.open(first_normalized) as normalized:
        assert not normalized.docinfo
        assert "/Metadata" not in normalized.Root
        assert "/PieceInfo" not in normalized.pages[0].obj


def test_normalized_copy_is_cached_by_source_content(tmp_path: Path):
    source = tmp_path / "source.pdf"
    _write_pdf_with_service_data(source, "1")

    first = normalized_pdf_copy(source, tmp_path / "cache")
    second = normalized_pdf_copy(source, tmp_path / "cache")

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.path == second.path
    assert first.sha256 == second.sha256


def test_candidate_groups_use_filename_or_normalized_text():
    documents = [
        {"id": 1, "original_file_name": "same.pdf", "content": "first"},
        {"id": 2, "original_file_name": "SAME.PDF", "content": "second"},
        {
            "id": 3,
            "original_file_name": "different-a.pdf",
            "content": "A sufficiently long text " * 4,
        },
        {
            "id": 4,
            "original_file_name": "different-b.pdf",
            "content": "  A sufficiently long\ntext  " * 4,
        },
    ]
    groups = candidate_document_groups(documents)
    assert [[item["id"] for item in group] for group in groups] == [[1, 2], [3, 4]]
    assert normalize_document_text(" A\u00a0B\nC ") == "a b c"
