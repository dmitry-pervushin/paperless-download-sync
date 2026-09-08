from impots_paperless.downloader import (
    Candidate,
    _clean_document_title,
    _collect_candidates,
    _content_disposition_filename,
    _filename,
    _open_year,
    _url_for_year,
    _year_label,
    _year_from_text,
)
from impots_paperless.manifest import (
    DownloadedDocument,
    document_date_from_filename,
    document_date_from_title,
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


def test_clean_title_removes_impots_service_text_and_surrounding_spaces():
    assert _clean_document_title(
        "  Visualiser Avis de taxes foncières 2025 7 RUE DESIREE CLARY, "
        "06 NICE   (nouvelle fenêtre)  "
    ) == "Avis de taxes foncières 2025 7 RUE DESIREE CLARY, 06 NICE"
    assert _clean_document_title("VisualiserSomething") == "VisualiserSomething"


def test_clean_title_removes_all_parenthesized_fragments():
    assert _clean_document_title(
        "Visualiser Déclaration (copie) 2023 (le 14/05/2023, à 12:54) "
        "(nouvelle fenêtre)"
    ) == "Déclaration 2023"
    assert _clean_document_title("Avis (note (interne)) 2024") == "Avis 2024"


def test_document_date_is_extracted_from_french_title_marker():
    assert document_date_from_title(
        "Déclaration des plus-values (le 14/05/2023, à 12:54)"
    ) == "2023-05-14"
    assert document_date_from_title("Déclaration (le 7/6/2022 à 09:30)") == "2022-06-07"
    assert document_date_from_title("Déclaration (le 31/02/2023, à 12:54)") is None
    assert document_date_from_title("Déclaration 2023") is None


def test_manifest_preserves_source_date_while_clean_title_removes_it(tmp_path):
    document = DownloadedDocument.create(
        tmp_path / "document.pdf",
        "a" * 64,
        "https://example.invalid/document",
        "Visualiser Déclaration (le 14/05/2023, à 12:54) (nouvelle fenêtre)",
        2023,
    )

    assert document.title == "Déclaration (le 14/05/2023, à 12:54)"
    assert _clean_document_title(document.title) == "Déclaration"


def test_document_date_is_recovered_from_legacy_generated_filename():
    assert document_date_from_filename(
        "2023 - Decla_en_ligne_le_14_05_2023_a_12_54_.pdf"
    )[0] == "2023-05-14"


def test_url_for_year_replaces_existing_year():
    assert (
        _url_for_year(
            "https://cfspart.impots.gouv.fr/enp/documents.do?n=2026&foo=bar",
            2025,
        )
        == "https://cfspart.impots.gouv.fr/enp/documents.do?n=2025&foo=bar"
    )


def test_open_year_prefers_real_year_control(monkeypatch):
    class Control:
        clicked = False

        def click(self, timeout):
            self.clicked = True

    class Page:
        def __init__(self):
            self.visited = []

        def goto(self, url, **kwargs):
            self.visited.append(url)

        def wait_for_timeout(self, milliseconds):
            pass

        def wait_for_load_state(self, state, timeout):
            pass

    page = Page()
    control = Control()
    monkeypatch.setattr(
        "impots_paperless.downloader._year_controls",
        lambda current_page: [(2022, control)],
    )

    method = _open_year(page, "https://example.invalid/documents", 2022)

    assert method == "year control"
    assert control.clicked is True
    assert page.visited == ["https://example.invalid/documents"]


def test_collect_candidates_includes_links_in_hidden_year_panels():
    class EmptyLocator:
        def count(self):
            return 0

    class ParentLocator:
        def inner_text(self, timeout):
            return "Avis de taxe d'habitation-CAP 2022"

    class HiddenAnchor:
        def inner_text(self, timeout):
            return "Avis de taxe d'habitation-CAP 2022"

        def get_attribute(self, name):
            if name == "href":
                return "Affichage_Document_PDF?idEnsua=taxe-habitation"
            return None

        def locator(self, selector):
            assert selector == "xpath=.."
            return ParentLocator()

        def is_visible(self):
            raise AssertionError("visibility must not exclude inactive year panels")

    class AnchorLocator:
        def count(self):
            return 1

        def nth(self, index):
            assert index == 0
            return HiddenAnchor()

    class Page:
        url = "https://cfspart.impots.gouv.fr/enp/documents.do?n=0"

        def locator(self, selector):
            if selector.startswith("form."):
                return EmptyLocator()
            if "a[href]" in selector:
                return AnchorLocator()
            raise AssertionError(selector)

    candidates = _collect_candidates(Page(), None)

    assert [(item.title, item.year) for item in candidates] == [
        ("Avis de taxe d'habitation-CAP 2022", 2022)
    ]
