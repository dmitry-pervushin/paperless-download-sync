from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from schwab_documents import downloader
from schwab_documents.catalog import Catalog
from schwab_documents.config import load_config
from test_schwab_documents import item


@pytest.mark.parametrize("requested", [(), ("Tax Forms",)])
@pytest.mark.parametrize("reset", [False, True])
def test_category_selection_reconciles_delayed_updates_and_late_resets(requested, reset, monkeypatch):
    clock = [0.0]
    reset_done = [False]
    monkeypatch.setattr(downloader.time, "monotonic", lambda: clock[0])
    class Chip:
        def __init__(self, label, selected):
            self.label, self.selected = label, selected
            self.pending = False
            self.presses = 0

        def inner_text(self):
            return self.label

        def get_attribute(self, name):
            assert name == "aria-pressed"
            return str(self.selected).lower()

        def evaluate(self, script):
            assert script == "(button) => button.click()"
            self.presses += 1
            self.pending = True

    labels = ["Statements", "Tax Forms", "Letters", "Reports & Plans", "Trade Confirms"]
    chips = [Chip(label, label != "Tax Forms") for label in labels]
    controls = SimpleNamespace(count=lambda: len(chips), all=lambda: chips)
    waits = []

    def wait(milliseconds):
        waits.append(milliseconds)
        clock[0] += milliseconds / 1000
        # Simulate the asynchronous UI update after the keyboard event returns.
        for chip in chips:
            if chip.pending:
                chip.selected = not chip.selected
                chip.pending = False
        if reset and not reset_done[0] and clock[0] >= 0.5:
            chips[1].selected = False
            reset_done[0] = True

    page = SimpleNamespace(locator=lambda _: controls, wait_for_timeout=wait)
    config = SimpleNamespace(selectors=SimpleNamespace(categories="chips"),
                             categories=requested, timeout_seconds=5)
    downloader.select_categories(page, config)
    assert waits
    assert all(chip.selected == (chip.label in (requested or labels)) for chip in chips)
    assert all(chip.presses <= (2 if reset else 1) for chip in chips)
    if reset:
        assert reset_done[0]
        assert chips[1].presses == 2


def test_category_selection_stops_if_the_ui_never_acknowledges_the_change(monkeypatch):
    chip = SimpleNamespace(inner_text=lambda: "Tax Forms", get_attribute=lambda _: "false", evaluate=lambda _: None)
    page = SimpleNamespace(locator=lambda _: SimpleNamespace(count=lambda: 5, all=lambda: [chip]),
                           wait_for_timeout=lambda _: None)
    config = SimpleNamespace(selectors=SimpleNamespace(categories="chips"), categories=(), timeout_seconds=1)
    ticks = iter([0, 0.5, 1])
    monkeypatch.setattr(downloader.time, "monotonic", lambda: next(ticks))
    with pytest.raises(RuntimeError, match="Tax Forms.*selected=true"):
        downloader.select_categories(page, config)


def test_search_clicks_button_and_uses_the_response_of_its_own_request(monkeypatch):
    from urllib.parse import urlencode
    events = []
    config = SimpleNamespace(selectors=SimpleNamespace(date_range="dates", search="search"),
                             date_range_label="Last 10 years", timeout_seconds=1, categories=())
    monkeypatch.setattr(downloader, "wait_initial_results", lambda *_: events.append("ready"))
    monkeypatch.setattr(downloader, "select_equity", lambda *_: events.append("account"))
    monkeypatch.setattr(downloader, "select_categories", lambda *_: events.append("categories"))

    @contextmanager
    def expect_request(predicate):
        def response():
            events.append("response")
            return SimpleNamespace(status=200, json=lambda: {"documents": []})
        query = urlencode({"documentTypes": list(downloader.CATEGORY_TYPES.values()), "timeFrame": "Last10Years"}, doseq=True)
        request = SimpleNamespace(url="https://client.schwab.com/api/is.StatementsWeb" + downloader.LIST_PATH + "?" + query,
                                  method="GET", response=response)
        assert predicate(request)
        assert not predicate(SimpleNamespace(url=request.url, method="POST"))
        events.append("listen")
        yield SimpleNamespace(value=request)

    controls = {
        "dates": SimpleNamespace(select_option=lambda **_: events.append("dates")),
        "search": SimpleNamespace(evaluate=lambda _: events.append("click"), is_enabled=lambda: True),
    }
    page = SimpleNamespace(locator=lambda selector: controls[selector], expect_request=expect_request)
    assert downloader.search(page, config, None, None) == []
    assert events == ["ready", "account", "dates", "categories", "listen", "click", "response"]


def test_search_rejects_a_partial_request_even_if_controls_look_selected():
    config = SimpleNamespace(categories=(), date_range_label="Last 10 years")
    request = SimpleNamespace(url="https://client.schwab.com/documents?documentTypes=STATEMENTS&timeFrame=Last10Years")
    with pytest.raises(RuntimeError, match="different document categories"):
        downloader.validate_search_filters(request, config, None, None)


def test_search_validates_custom_dates_in_the_submitted_request():
    from datetime import date
    config = SimpleNamespace(categories=("Tax Forms",))
    request = SimpleNamespace(url="https://client.schwab.com/documents?documentTypes=TAXFORMS&fromDate=01%2F01%2F2026&toDate=12%2F30%2F2026")
    downloader.validate_search_filters(request, config, date(2026, 1, 1), date(2026, 12, 30))
    with pytest.raises(RuntimeError, match="different date range"):
        downloader.validate_search_filters(request, config, date(2025, 1, 1), date(2026, 12, 30))


def test_initial_result_loading_finishes_before_filters_can_be_changed():
    waits = []
    rows = SimpleNamespace(count=lambda: 2 if waits else 0)
    table = SimpleNamespace(locator=lambda _: rows)
    empty = SimpleNamespace(count=lambda: 0)
    controls = {"table": table, "empty": empty}
    config = SimpleNamespace(timeout_seconds=1,
                             selectors=SimpleNamespace(results="table", rows="rows", empty="empty"))
    page = SimpleNamespace(locator=lambda selector: controls[selector],
                           wait_for_timeout=lambda milliseconds: waits.append(milliseconds))
    downloader.wait_initial_results(page, config)
    assert waits == [100]


def test_download_request_id_is_checked_before_file_can_be_saved(tmp_path):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("{}")
    config = load_config(config_path).schwab

    @contextmanager
    def request(*args):
        yield SimpleNamespace(value=SimpleNamespace(post_data_json={"documentId": "other", "downloadFileType": "PDF"}))

    @contextmanager
    def download(*args):
        yield SimpleNamespace(value=None)

    row = SimpleNamespace(locator=lambda _: SimpleNamespace(press=lambda _: None))
    page = SimpleNamespace(expect_request=request, expect_download=download)
    document = downloader.parse_documents({"documents": [item()]})[0]
    with Catalog(config.legacy_catalog, config.download_dir) as catalog:
        with pytest.raises(RuntimeError, match="does not match"):
            downloader.download_row(page, row, document, config, catalog)
        assert catalog.status()["artifacts"] == 0


def test_premature_end_of_pagination_marks_manifest_incomplete(tmp_path, monkeypatch):
    config_path = tmp_path / "config.yaml"
    config_path.write_text("{}")
    config = load_config(config_path).schwab
    page = SimpleNamespace(locator=lambda selector: SimpleNamespace(
        inner_text=lambda: "Equity Award Center", count=lambda: 0))

    @contextmanager
    def browser(*args):
        yield page

    monkeypatch.setattr(downloader, "browser_page", browser)
    monkeypatch.setattr(downloader, "open_documents", lambda *args: None)
    monkeypatch.setattr(downloader, "search", lambda *args: downloader.parse_documents(
        {"documents": [item("first"), item("second")]}))
    monkeypatch.setattr(downloader, "wait_rows", lambda *args: SimpleNamespace(count=lambda: 1, nth=lambda _: None))
    monkeypatch.setattr(downloader, "download_row", lambda *args: True)
    with pytest.raises(RuntimeError, match="Pagination ended"):
        downloader.run(config, "download")
    import json
    assert not (config.download_dir / "manifest.json").exists()
    payload = json.loads((config.download_dir / "manifest.incomplete.json").read_text())
    assert payload["complete"] is False


def test_failed_new_download_preserves_the_published_complete_archive(tmp_path, monkeypatch):
    import json
    import pikepdf
    from schwab_documents.catalog import Candidate
    from schwab_documents.cli import checked_manifest

    config_path = tmp_path / "config.yaml"
    config_path.write_text("{}")
    config = load_config(config_path).schwab
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(tmp_path / "old.pdf")
    with Catalog(config.legacy_catalog, config.download_dir) as catalog:
        catalog.store(Candidate("Equity", "Old statement", "2026-01-01", "old"), tmp_path / "old.pdf")
        catalog.checkpoint(complete=True)
    manifest_path = config.download_dir / "manifest.json"
    before = manifest_path.read_bytes()

    @contextmanager
    def broken_browser(*args):
        raise RuntimeError("could not connect")
        yield

    monkeypatch.setattr(downloader, "browser_page", broken_browser)
    with pytest.raises(RuntimeError, match="connect"):
        downloader.run(config, "download")
    assert manifest_path.read_bytes() == before
    assert len(checked_manifest(manifest_path)) == 1
    partial = json.loads((config.download_dir / "manifest.incomplete.json").read_text())
    assert partial["complete"] is False
    report = json.loads((config.legacy_catalog.parent / "download-report.json").read_text())
    assert report["phase"] == "browser"
    assert report["error_message"] == "could not connect"


def test_partial_new_files_are_not_added_to_the_previous_complete_manifest(tmp_path, monkeypatch):
    import json
    import pikepdf
    from schwab_documents.catalog import Candidate

    config_path = tmp_path / "config.yaml"
    config_path.write_text("{}")
    config = load_config(config_path).schwab
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.save(tmp_path / "old.pdf")
    with Catalog(config.legacy_catalog, config.download_dir) as catalog:
        catalog.store(Candidate("Equity", "Old statement", "2026-01-01", "old"), tmp_path / "old.pdf")
        catalog.checkpoint(complete=True)
    original = (config.download_dir / "manifest.json").read_bytes()
    page = SimpleNamespace(locator=lambda selector: SimpleNamespace(
        inner_text=lambda: "Equity Award Center", count=lambda: 0))

    @contextmanager
    def browser(*args):
        yield page

    def save_first(page, row, document, config, catalog):
        path = tmp_path / "new.pdf"
        with pikepdf.new() as pdf:
            pdf.add_blank_page(page_size=(200, 300))
            pdf.save(path)
        return catalog.store(document.candidate, path)

    monkeypatch.setattr(downloader, "browser_page", browser)
    monkeypatch.setattr(downloader, "open_documents", lambda *args: None)
    monkeypatch.setattr(downloader, "search", lambda *args: downloader.parse_documents(
        {"documents": [item("first"), item("second")]}))
    monkeypatch.setattr(downloader, "wait_rows", lambda *args: SimpleNamespace(count=lambda: 1, nth=lambda _: None))
    monkeypatch.setattr(downloader, "download_row", save_first)
    with pytest.raises(RuntimeError, match="Pagination ended"):
        downloader.run(config, "download")
    assert (config.download_dir / "manifest.json").read_bytes() == original
    partial = json.loads((config.download_dir / "manifest.incomplete.json").read_text())
    assert len(partial["documents"]) == 2
    assert partial["complete"] is False


def test_browser_errors_hide_signed_urls_and_websocket_endpoints():
    message = downloader.safe_error(RuntimeError("failed https://example.invalid/a?token=secret and ws://127.0.0.1:9233/devtools/browser/private"))
    assert "secret" not in message
    assert "devtools" not in message
