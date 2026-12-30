from __future__ import annotations

import re
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from paperless_import_common.browser import expect_download
from paperless_import_common.console import download_progress

from .browser import browser_page, open_documents
from .catalog import Candidate, Catalog, atomic_json
from .config import SchwabConfig

LIST_PATH = "/StatementsInterface/Statements/equity-awards-center/documents"
DOWNLOAD_PATH = "/StatementsInterface/Statements/download"
CATEGORY_TYPES = {
    "Statements": "STATEMENTS", "Tax Forms": "TAXFORMS", "Letters": "LETTERS",
    "Reports & Plans": "REPORTS_AND_PLANNING", "Trade Confirms": "CONFIRMS",
}


def text(value: str) -> str:
    return " ".join(value.split())


def safe_error(exc: BaseException) -> str:
    """Keep actionable browser diagnostics without signed URLs or tokens."""
    message = re.sub(r"(?:https?|wss?|blob)://[^\s<>\"']+", "<url>", str(exc))
    message = re.sub(r"(?i)\b(authorization|access_token|refresh_token|documentId)\s*[:=]\s*[^\s,}]+",
                     r"\1=<redacted>", message)
    return message[:2000]


@dataclass(frozen=True)
class EquityDocument:
    candidate: Candidate
    display_date: str
    formats: tuple[str, ...]
    name: str
    account: str


def parse_documents(payload: dict) -> list[EquityDocument]:
    if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
        raise ValueError("Schwab returned an unexpected Equity Award Center document list")
    result = []
    seen = set()
    for item in payload["documents"]:
        if not isinstance(item, dict):
            raise ValueError("Invalid document record")
        source_id = str(item.get("documentId") or "")
        name, account = str(item.get("documentName") or ""), str(item.get("accountDisplayName") or "")
        created = datetime.strptime(item["date"], "%m/%d/%Y").date().isoformat()
        formats = item.get("downloadOptions")
        if not source_id or not name or not account or not isinstance(formats, list):
            raise ValueError("Incomplete Equity Award Center document metadata")
        candidate = Candidate(account_key=account, source_id=source_id,
                              title=f"{name} — {account}", created=created,
                              category=str(item["type"]))
        if candidate.key in seen:
            raise ValueError("Duplicate Schwab document identity in the result list")
        seen.add(candidate.key)
        result.append(EquityDocument(candidate, item["date"], tuple(str(x).upper() for x in formats), name, account))
    # EAC appends tax forms to the response independently of date order; the
    # visible table applies a stable descending date sort across all categories.
    return sorted(result, key=lambda x: x.candidate.created, reverse=True)


def select_equity(page, config: SchwabConfig) -> None:
    selector = page.locator(config.selectors.account)
    if "Equity Award Center" not in selector.inner_text():
        if selector.get_attribute("aria-expanded") != "true":
            selector.click()
        option = page.locator(config.selectors.account_options).filter(has_text=re.compile(r"Equity Award Center"))
        if option.count() != 1:
            raise RuntimeError("Cannot select one unambiguous Equity Award Center account")
        option.click()
    deadline = time.monotonic() + config.timeout_seconds
    while "Equity Award Center" not in selector.inner_text():
        if time.monotonic() > deadline:
            raise RuntimeError("Equity Award Center account selection did not take effect")
        page.wait_for_timeout(100)
    # A selected account switch can still be fetching its results; Search below
    # observes the specific EAC response and replaces any earlier brokerage rows.


def select_categories(page, config: SchwabConfig) -> None:
    chips = page.locator(config.selectors.categories)
    if chips.count() != 5:
        raise RuntimeError("Document category controls changed; refusing a partial search")
    known = {text(chip.inner_text()) for chip in chips.all()}
    requested = set(config.categories) if config.categories else known
    if not requested.issubset(known):
        raise ValueError("Unknown document category in schwab.categories")
    deadline = time.monotonic() + config.timeout_seconds
    stable_since = None
    while True:
        if time.monotonic() >= deadline:
            raise RuntimeError("The document categories did not reach a stable selection")
        controls = [(chip, text(chip.inner_text()), chip.get_attribute("aria-pressed"))
                    for chip in chips.all()]
        if {label for _, label, _ in controls} != known:
            raise RuntimeError("Document category controls changed during selection")
        if any(state not in {"true", "false"} for _, _, state in controls):
            raise RuntimeError("Cannot determine a document category's selected state")
        mismatches = [(chip, label) for chip, label, state in controls
                      if (state == "true") != (label in requested)]
        if mismatches:
            stable_since = None
            chip, label = mismatches[0]
            desired = "true" if label in requested else "false"
            # The sdps-chips host and floating Quick Quote widget can intercept
            # pointer events over the nested button. Activate the exact button
            # through its DOM click handler, then verify the resulting state.
            chip.evaluate("(button) => button.click()")
            # Schwab updates aria-pressed asynchronously after handling a click.
            # Wait for the acknowledged state before checking the next filter
            # or submitting Search; do not toggle again while it is pending.
            while chip.get_attribute("aria-pressed") != desired:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Document category {label!r} did not become selected={desired}")
                page.wait_for_timeout(100)
            # The web component acknowledges before the app commits its state;
            # allow that update to propagate before clicking another category.
            page.wait_for_timeout(250)
        else:
            if stable_since is None:
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= 0.5:
                return
            page.wait_for_timeout(100)


def validate_search_filters(request, config: SchwabConfig, start: date | None, end: date | None) -> None:
    query = parse_qs(urlsplit(request.url).query)
    requested = config.categories or CATEGORY_TYPES.keys()
    expected = {CATEGORY_TYPES[label] for label in requested}
    if set(query.get("documentTypes", ())) != expected:
        raise RuntimeError("Schwab submitted different document categories than requested; refusing a partial archive")
    if start and end:
        if (query.get("fromDate") != [start.strftime("%m/%d/%Y")]
                or query.get("toDate") != [end.strftime("%m/%d/%Y")]):
            raise RuntimeError("Schwab submitted a different date range than requested")
    else:
        compact = lambda value: re.sub(r"[^a-z0-9]", "", value.casefold())
        if [compact(value) for value in query.get("timeFrame", ())] != [compact(config.date_range_label)]:
            raise RuntimeError("Schwab submitted a different date period than requested")


def search(page, config: SchwabConfig, start: date | None, end: date | None) -> list[EquityDocument]:
    wait_initial_results(page, config)
    select_equity(page, config)
    s = config.selectors
    dates = page.locator(s.date_range)
    if start or end:
        if not start or not end:
            raise ValueError("Both --from and --to are required for a custom date range")
        dates.select_option(value="SpecifyDateRange")
        for selector, value in ((s.date_from, start), (s.date_to, end)):
            field = page.locator(selector)
            formatted = value.strftime("%m/%d/%Y")
            field.fill(formatted)
            field.press("Tab")
            if field.input_value() != formatted:
                raise RuntimeError("Schwab did not accept the requested date filter")
    else:
        dates.select_option(label=config.date_range_label)
    select_categories(page, config)
    button = page.locator(s.search)
    deadline = time.monotonic() + config.timeout_seconds
    while not button.is_enabled():
        if time.monotonic() >= deadline:
            raise RuntimeError("The Schwab Search button did not become enabled")
        page.wait_for_timeout(100)
    # Bind the result to the request started by Search. A response from an
    # earlier account/default-filter search can still be in flight here.
    with page.expect_request(lambda r: urlsplit(r.url).path.endswith(LIST_PATH) and r.method == "GET") as request:
        button.evaluate("(button) => button.click()")
    validate_search_filters(request.value, config, start, end)
    response = request.value.response()
    if response is None:
        raise RuntimeError("Equity Award Center search did not return a response")
    if response.status != 200:
        raise RuntimeError(f"Equity Award Center search failed (HTTP {response.status})")
    payload = response.json()
    documents = parse_documents(payload)
    # Never silently accept a backend response outside a requested custom range.
    if start and any(not start.isoformat() <= x.candidate.created <= end.isoformat() for x in documents):
        raise RuntimeError("Schwab returned documents outside the requested date range")
    return documents


def wait_initial_results(page, config: SchwabConfig) -> None:
    # Schwab renders the controls before its initial results arrive; changing
    # them during that initialization can be silently overwritten.
    deadline = time.monotonic() + config.timeout_seconds
    while True:
        rows = page.locator(config.selectors.results).locator(config.selectors.rows)
        empty = page.locator(config.selectors.empty)
        if rows.count() or (empty.count() and empty.first.is_visible()):
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("The initial Schwab document results did not finish loading")
        page.wait_for_timeout(100)


def row_matches(row, document: EquityDocument) -> bool:
    cells = row.locator("sdps-table-cell")
    if cells.count() < 6:
        return False
    return (text(cells.nth(0).inner_text()) == document.display_date
            and text(cells.nth(1).inner_text()) == document.candidate.category
            and document.account in text(cells.nth(2).inner_text())
            and text(cells.nth(3).locator("button").first.inner_text()) == document.name)


def wait_rows(page, config: SchwabConfig, documents: list[EquityDocument], offset: int):
    deadline = time.monotonic() + config.timeout_seconds
    while time.monotonic() < deadline:
        rows = page.locator(config.selectors.results).locator(config.selectors.rows)
        size = rows.count()
        if size and size <= len(documents) - offset:
            if all(row_matches(rows.nth(i), documents[offset + i]) for i in range(size)):
                return rows
        page.wait_for_timeout(100)
    raise RuntimeError("The visible table does not match the EAC response in date order")


def download_row(page, row, document: EquityDocument, config: SchwabConfig, catalog: Catalog) -> bool:
    # Validate the actual requested ID as well as visible metadata. This handles
    # distinct documents with identical dates, names and account labels safely.
    with page.expect_request(lambda r: DOWNLOAD_PATH in urlsplit(r.url).path and r.method == "POST") as request:
        with expect_download(page) as downloaded:
            row.locator(config.selectors.download).press("Enter")
    download = downloaded.value
    temporary = None
    try:
        data = request.value.post_data_json
        if data.get("documentId") != document.candidate.source_id or str(data.get("downloadFileType", "")).upper() != "PDF":
            raise RuntimeError("The download request does not match the intended source document")
        if download.failure():
            raise RuntimeError("Schwab PDF download failed")
        config.download_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=config.download_dir, suffix=".part", delete=False) as handle:
            temporary = Path(handle.name)
        download.save_as(temporary)
        return catalog.store(document.candidate, temporary)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
        if download is not None:
            download.delete()


def run(config: SchwabConfig, mode: str, *, start: date | None = None, end: date | None = None) -> dict:
    scope = {"source": "equity-award-center", "from": str(start) if start else None,
             "to": str(end) if end else None, "categories": list(config.categories)}
    report = {"scope": scope, "seen": 0, "downloaded": 0, "unchanged": 0, "unsupported": 0}
    with Catalog(config.catalog, config.download_dir) as catalog:
        run_id = catalog.start(mode, scope)
        phase = "browser"
        try:
            with browser_page(config) as page:
                phase = "login"
                open_documents(page, config)
                phase = "search"
                documents = search(page, config, start, end)
                report["seen"] = len(documents)
                for document in documents:
                    catalog.observe(document.candidate)
                if mode == "download" and documents:
                    phase = "download"
                    offset = 0
                    for page_number in range(1, config.max_pages + 1):
                        if "Equity Award Center" not in page.locator(config.selectors.account).inner_text():
                            raise RuntimeError("The selected source account changed")
                        rows = wait_rows(page, config, documents, offset)
                        for i in range(rows.count()):
                            document = documents[offset + i]
                            title = f"{document.candidate.created} {document.candidate.title}"
                            if "PDF" not in document.formats:
                                report["unsupported"] += 1
                                download_progress(offset + i + 1, len(documents), title, "skipped (PDF unavailable)")
                                continue
                            changed = download_row(page, rows.nth(i), document, config, catalog)
                            report["downloaded" if changed else "unchanged"] += 1
                            download_progress(offset + i + 1, len(documents), title,
                                              "saved" if changed else "already downloaded")
                        offset += rows.count()
                        if offset == len(documents):
                            break
                        next_page = page.locator(config.selectors.next_page)
                        if next_page.count() != 1 or not next_page.is_visible() or next_page.get_attribute("aria-disabled") == "true":
                            raise RuntimeError("Pagination ended before all EAC documents were processed")
                        next_page.press("Enter")
                    else:
                        raise RuntimeError("Pagination exceeded max_pages")
                report.update(state="complete", phase="finished")
                if mode == "download":
                    phase = "publish_manifest"
                    catalog.export(complete=True, download_run={"id": run_id, "scope": scope})
                catalog.finish(run_id, "complete", report)
        except BaseException as exc:
            report.update(state="incomplete", phase=phase, error=type(exc).__name__, error_message=safe_error(exc))
            catalog.finish(run_id, "incomplete", report)
            if mode == "download":
                # Publish only successful snapshots. Preserve the last complete
                # archive even when a newer login/search/download fails. A sync
                # still stops here and never imports after a failed download.
                partial = catalog.export(complete=False, path=config.download_dir / "manifest.incomplete.json")
                manifest = config.download_dir / "manifest.json"
                if not manifest.exists():
                    atomic_json(manifest, partial)
            raise
        finally:
            atomic_json(config.catalog.parent / f"{mode}-report.json", report)
    return report
