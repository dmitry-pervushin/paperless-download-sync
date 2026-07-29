from pathlib import Path

from impots_paperless.files import is_pdf, safe_filename, sha256_file, unique_path


def test_safe_filename_removes_path_characters():
    assert safe_filename('../Avis: impôt/2025?.pdf') == '-Avis- impôt-2025-.pdf'


def test_is_pdf_checks_magic_or_content_type():
    assert is_pdf(b"%PDF-1.7\n")
    assert is_pdf(b"data", "application/pdf; charset=binary")
    assert not is_pdf(b"<html>", "text/html")


def test_unique_path_reuses_identical_file(tmp_path: Path):
    path = tmp_path / "document.pdf"
    path.write_bytes(b"same")
    digest = sha256_file(path)
    assert unique_path(tmp_path, "document.pdf", digest) == path


def test_unique_path_disambiguates_different_file(tmp_path: Path):
    path = tmp_path / "document.pdf"
    path.write_bytes(b"old")
    digest = "a" * 64
    assert unique_path(tmp_path, "document.pdf", digest).name == "document-aaaaaaaaaa.pdf"
