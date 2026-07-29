from impots_paperless.downloader import (
    Candidate,
    _clean_document_title,
    _content_disposition_filename,
    _filename,
    _url_for_year,
    _year_label,
    _year_from_text,
)


def test_rfc5987_filename():
    value = "attachment; filename*=UTF-8''Avis%20imp%C3%B4t.pdf"
    assert _content_disposition_filename(value) == "Avis impôt.pdf"


def test_filename_adds_year():
    candidate = Candidate(
        "https://example.invalid/download?id=1", "Avis impôt", 2025
    )
    assert _filename(candidate, {}) == "2025 - Avis impôt.pdf"


def test_year_from_text():
    assert _year_from_text("Avis 2023", "x") == 2023
    assert _year_from_text("nothing") is None


def test_year_tab_labels():
    assert _year_label("Année 2026") == 2026
    assert _year_label("  2017  ") == 2017
    assert _year_label("Avis 2025") is None


def test_clean_form_button_title():
    assert (
        _clean_document_title(
            "« Visualiser PDF »\u00a0\u00a0Avis de situation déclarative 2026\u00a0\u00a0"
        )
        == "Avis de situation déclarative 2026"
    )


def test_url_for_year_replaces_existing_year():
    assert (
        _url_for_year(
            "https://cfspart.impots.gouv.fr/enp/documents.do?n=2026&foo=bar",
            2025,
        )
        == "https://cfspart.impots.gouv.fr/enp/documents.do?n=2025&foo=bar"
    )
