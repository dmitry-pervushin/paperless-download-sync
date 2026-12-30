from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from email.message import Message
from pathlib import Path
from urllib.parse import (
    parse_qsl,
    unquote,
    urlencode,
    urljoin,
    urlparse,
    urlsplit,
    urlunsplit,
)

from playwright.sync_api import (
    BrowserContext,
    Locator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

from paperless_import_common.browser import ChromeConfig, chrome_page
from paperless_import_common.console import download_progress

from .config import ImpotsConfig
from .files import is_pdf, safe_filename, unique_path
from .manifest import (
    DownloadedDocument,
    clean_document_title,
    load_download_manifest,
    source_document_title,
    write_download_manifest,
)

LOGIN_URL = "https://cfspart.impots.gouv.fr/"
YEAR_RE = re.compile(r"\b(20\d{2})\b")
DOCUMENT_HINT_RE = re.compile(
    r"(avis|déclaration|declaration|échéancier|echeancier|impôt|impot|"
    r"taxe|revenu|asdir|document|facture)",
    re.IGNORECASE,
)
DOWNLOAD_HINT_RE = re.compile(
    r"(pdf|telecharg|télécharg|document|consult|visualis|avis|declar)",
    re.IGNORECASE,
)
NAVIGATION_LABELS = {
    "accueil impots.gouv.fr",
    "mon espace finances publiques",
    "documents",
    "déclarer",
    "declarer",
    "déclaration par un tiers",
    "declaration par un tiers",
    "déclaration en ligne",
    "declaration en ligne",
    "paiement des factures publiques",
    "taxe de séjour",
}


@dataclass(frozen=True)
class Candidate:
    url: str
    title: str
    year: int | None


def _content_disposition_filename(value: str) -> str | None:
    if not value:
        return None
    message = Message()
    message["content-disposition"] = value
    filename = message.get_filename()
    return unquote(filename) if filename else None


def _filename(candidate: Candidate, headers: dict[str, str]) -> str:
    disposition = headers.get("content-disposition", "")
    from_header = _content_disposition_filename(disposition)
    if from_header:
        name = from_header
    else:
        url_name = Path(unquote(urlparse(candidate.url).path)).name
        name = url_name if url_name.lower().endswith(".pdf") else candidate.title
    name = safe_filename(name, "document.pdf")
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    if candidate.year and not YEAR_RE.search(name):
        name = f"{candidate.year} - {name}"
    return name


def _text(locator: Locator) -> str:
    try:
        return " ".join(locator.inner_text(timeout=1_000).split())
    except Exception:
        return ""


def _year_from_text(*values: str) -> int | None:
    for value in values:
        match = YEAR_RE.search(value)
        if match:
            return int(match.group(1))
    return None


def _year_label(value: str) -> int | None:
    normalized = " ".join(value.split())
    match = re.fullmatch(r"(?:Année\s+)?(20\d{2})", normalized, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _clean_document_title(value: str) -> str:
    return clean_document_title(value)


def _source_document_title(value: str) -> str:
    return source_document_title(value)


def _is_logged_in(page: Page) -> bool:
    host = urlparse(page.url).hostname or ""
    if host == "cfspart.impots.gouv.fr":
        body = page.locator("body")
        text = _text(body).lower()
        return "documents" in text or "déconnexion" in text or "deconnexion" in text
    return False


def _wait_for_login(page: Page, timeout_seconds: int) -> None:
    print(
        "\nA browser window is open. Sign in to your personal impots.gouv.fr "
        "space and enter the security code there. Credentials never pass "
        "through this program.\n"
    )
    deadline = datetime.now().timestamp() + timeout_seconds
    while datetime.now().timestamp() < deadline:
        if _is_logged_in(page):
            return
        page.wait_for_timeout(1_000)
    raise TimeoutError(
        f"Login was not detected within {timeout_seconds} seconds. "
        "Run the command again when ready."
    )


def _open_documents(page: Page) -> None:
    candidates = page.get_by_text(re.compile(r"^\s*Documents\s*$", re.I))
    for index in range(candidates.count()):
        item = candidates.nth(index)
        try:
            if item.is_visible():
                item.click(timeout=5_000)
                page.wait_for_load_state("domcontentloaded")
                page.wait_for_timeout(1_000)
                return
        except Exception:
            continue
    if "document" not in page.url.lower():
        raise RuntimeError(
            "Could not open the Documents section automatically. "
            "Open it in the browser and run the command again; the saved "
            "browser profile will keep the session."
        )


def _year_controls(page: Page) -> list[tuple[int, Locator]]:
    found: dict[int, Locator] = {}
    controls = page.locator("a, button, [role=tab]")
    for index in range(controls.count()):
        control = controls.nth(index)
        label = _text(control)
        year = _year_label(label)
        if year is None:
            continue
        try:
            disabled = control.is_disabled() or control.get_attribute("aria-disabled") == "true"
            if control.is_visible() and not disabled:
                found[year] = control
        except Exception:
            continue
    return sorted(found.items(), reverse=True)


def _displayed_years(page: Page) -> list[int]:
    years: set[int] = set()
    controls = page.locator(".blocAnnee, [role=tab], a, button")
    for index in range(controls.count()):
        year = _year_label(_text(controls.nth(index)))
        if year is not None:
            years.add(year)
    return sorted(years, reverse=True)


def _wait_for_document_controls(page: Page) -> None:
    try:
        page.wait_for_selector(
            ".fr-accordion-annee, [role=tab], .blocAnnee",
            state="attached",
            timeout=10_000,
        )
    except Exception:
        # Older versions of the site may not expose year controls at all.
        pass


def _url_for_year(current_url: str, year: int) -> str:
    parts = urlsplit(current_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["n"] = str(year)
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
    )


def _open_year(page: Page, documents_url: str, year: int) -> str:
    page.goto(
        documents_url,
        wait_until="domcontentloaded",
        timeout=30_000,
    )
    page.wait_for_timeout(500)
    controls = dict(_year_controls(page))
    control = controls.get(year)
    if control is not None:
        try:
            control.click(timeout=10_000)
            page.wait_for_load_state("domcontentloaded", timeout=10_000)
            page.wait_for_timeout(1_000)
            return "year control"
        except Exception as exc:
            print(f"Warning: could not activate year control {year}: {exc}")

    page.goto(
        _url_for_year(documents_url, year),
        wait_until="domcontentloaded",
        timeout=30_000,
    )
    page.wait_for_timeout(1_000)
    return "URL fallback"


def _collect_candidates(page: Page, year: int | None) -> list[Candidate]:
    result: list[Candidate] = []
    forms = page.locator(
        'form.formdocuments, form.formdocuments_lies, '
        'form[action*="Affichage_Document_PDF"]'
    )
    for index in range(forms.count()):
        form = forms.nth(index)
        try:
            action = (form.get_attribute("action") or "").strip()
            method = (form.get_attribute("method") or "GET").upper()
            if not action or method != "GET":
                continue
            fields = form.locator("input[name]")
            parameters: list[tuple[str, str]] = []
            for field_index in range(fields.count()):
                field = fields.nth(field_index)
                name = (field.get_attribute("name") or "").strip()
                value = field.get_attribute("value") or ""
                if name:
                    parameters.append((name, value))
            if not parameters:
                continue
            button = form.locator('button[type="submit"], input[type="submit"]').first
            title = _source_document_title(
                (button.get_attribute("title") or "")
                if button.count()
                else ""
            )
            if title == "Document fiscal":
                labelled_by = (
                    button.get_attribute("aria-labelledby") or ""
                    if button.count()
                    else ""
                )
                for element_id in labelled_by.split():
                    if element_id.startswith(("doc-item-", "xs_doc-item-")):
                        labelled = page.locator(f"#{element_id}")
                        if labelled.count():
                            title = _source_document_title(_text(labelled.first))
                            break
            url = urljoin(page.url, action)
            separator = "&" if "?" in url else "?"
            url = f"{url}{separator}{urlencode(parameters)}"
            result.append(
                Candidate(
                    url=url,
                    title=title,
                    year=year or _year_from_text(title),
                )
            )
        except Exception as exc:
            print(f"Warning: could not read a document form: {exc}")

    anchors = page.locator("main a[href], #contenu a[href], #content a[href]")
    if anchors.count() == 0:
        anchors = page.locator("a[href]")
    for index in range(anchors.count()):
        anchor = anchors.nth(index)
        try:
            href = (anchor.get_attribute("href") or "").strip()
            title = _text(anchor) or (anchor.get_attribute("title") or "").strip()
        except Exception:
            continue
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        if _year_label(title) is not None:
            continue
        if title.casefold() in NAVIGATION_LABELS:
            continue
        context_text = title
        try:
            context_text += " " + _text(anchor.locator("xpath=.."))
        except Exception:
            pass
        absolute = urljoin(page.url, href)
        if (
            href.lower().endswith(".pdf")
            or DOWNLOAD_HINT_RE.search(href)
            or DOCUMENT_HINT_RE.search(context_text)
        ):
            result.append(
                Candidate(
                    url=absolute,
                    title=title or "Document fiscal",
                    year=year or _year_from_text(context_text, absolute),
                )
            )
    unique: dict[str, Candidate] = {}
    for candidate in result:
        unique.setdefault(candidate.url, candidate)
    return list(unique.values())


def _discover(page: Page, diagnostic_profile_dir: Path | None = None) -> list[Candidate]:
    seen: dict[str, Candidate] = {}
    _wait_for_document_controls(page)
    years = _displayed_years(page)
    if not years:
        current_year = _year_from_text(page.url)
        years = [current_year] if current_year is not None else []
    if not years:
        print("Warning: no year tabs detected; scanning the current page.")
        candidates = _collect_candidates(page, None)
        if diagnostic_profile_dir is not None:
            diagnostic_dir = _write_diagnostics(page, diagnostic_profile_dir)
            print(
                "The page may expose only part of the document history. "
                f"Local diagnostics were saved in {diagnostic_dir}."
            )
        return candidates

    # The current DSFR layout renders every year's documents in the DOM at once,
    # with inactive desktop tabs and mobile accordions merely hidden by CSS.  A
    # single unscoped scan preserves the year found in each document title and
    # avoids assigning all hidden documents to whichever tab was clicked first.
    embedded_year_controls = page.locator("button.fr-accordion-annee").count()
    if embedded_year_controls >= len(years):
        candidates = _collect_candidates(page, None)
        print("Years present in page: " + ", ".join(str(year) for year in years))
        for year in years:
            count = sum(candidate.year == year for candidate in candidates)
            print(f"Year {year}: {count} PDF links in embedded panels")
        return candidates

    print("Years to probe: " + ", ".join(str(year) for year in years))
    documents_url = page.url
    for year in years:
        try:
            selection_method = _open_year(page, documents_url, year)
        except Exception as exc:
            print(f"Warning: could not probe year {year}: {exc}")
            continue
        year_candidates = _collect_candidates(page, year)
        print(
            f"Year {year}: {len(year_candidates)} PDF forms "
            f"via {selection_method}"
        )
        for candidate in year_candidates:
            seen.setdefault(candidate.url, candidate)
    return list(seen.values())


def _write_diagnostics(page: Page, profile_dir: Path) -> Path:
    directory = profile_dir.parent / "diagnostics"
    directory.mkdir(parents=True, exist_ok=True)
    html_path = directory / "documents-page.html"
    screenshot_path = directory / "documents-page.png"
    html_path.write_text(page.content(), encoding="utf-8")
    page.screenshot(path=str(screenshot_path), full_page=True)
    for index, frame in enumerate(page.frames[1:], 1):
        try:
            (directory / f"documents-frame-{index}.html").write_text(
                frame.content(), encoding="utf-8"
            )
        except Exception:
            pass
    return directory


def _fetch_pdf(
    context: BrowserContext, candidate: Candidate
) -> tuple[bytes, dict[str, str]] | None:
    response = context.request.get(candidate.url, timeout=120_000)
    if not response.ok:
        print(f"Warning: HTTP {response.status} for {candidate.title}")
        return None
    body = response.body()
    headers = {key.lower(): value for key, value in response.headers.items()}
    if not is_pdf(body, headers.get("content-type", "")):
        return None
    return body, headers


def download_all(
    config: ImpotsConfig, *, diagnostics_only: bool = False
) -> list[DownloadedDocument]:
    config.download_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = config.download_dir / "manifest.json"
    existing = load_download_manifest(manifest_path)
    by_hash = {item.sha256: item for item in existing if Path(item.path).exists()}
    by_source_url = {item.source_url: item for item in by_hash.values()}
    documents = list(by_hash.values())

    browser = config.browser or ChromeConfig(
        profile=config.browser_profile,
        downloads_dir=config.browser_profile.parent / "browser-downloads",
        headless=config.headless,
    )
    with chrome_page(browser, hosts=("impots.gouv.fr",), login_url=LOGIN_URL) as page:
        context = page.context
        if not _is_logged_in(page):
            page.goto(LOGIN_URL, wait_until="domcontentloaded")
        _wait_for_login(page, config.login_timeout_seconds)
        _open_documents(page)
        candidates = _discover(page, config.browser_profile)
        if not candidates:
            diagnostic_dir = _write_diagnostics(page, config.browser_profile)
            raise RuntimeError(
                "No document links were found. The site layout may have changed. "
                f"Local diagnostics were saved in {diagnostic_dir}."
            )
        print(f"Found {len(candidates)} candidate document links.")
        if diagnostics_only:
            diagnostic_dir = _write_diagnostics(page, config.browser_profile)
            print(f"Local diagnostics: {diagnostic_dir}")
            return documents
        downloaded_pdf_count = 0
        for number, candidate in enumerate(candidates, 1):
            if candidate.url in by_source_url:
                downloaded_pdf_count += 1
                download_progress(number, len(candidates), candidate.title, "already downloaded")
                continue
            try:
                fetched = _fetch_pdf(context, candidate)
            except PlaywrightTimeoutError:
                download_progress(number, len(candidates), candidate.title, "failed (timeout)")
                continue
            except Exception as exc:
                download_progress(number, len(candidates), candidate.title, f"failed: {exc}")
                continue
            if fetched is None:
                download_progress(number, len(candidates), candidate.title, "skipped (no PDF returned)")
                continue
            data, headers = fetched
            digest = hashlib.sha256(data).hexdigest()
            if digest in by_hash:
                downloaded_pdf_count += 1
                download_progress(number, len(candidates), candidate.title, "already downloaded")
                continue
            filename = _filename(candidate, headers)
            target = unique_path(config.download_dir, filename, digest)
            target.write_bytes(data)
            item = DownloadedDocument.create(
                target, digest, candidate.url, candidate.title, candidate.year
            )
            by_hash[digest] = item
            by_source_url[candidate.url] = item
            documents.append(item)
            downloaded_pdf_count += 1
            write_download_manifest(manifest_path, documents)
            download_progress(number, len(candidates), candidate.title, "saved")
        if downloaded_pdf_count == 0:
            diagnostic_dir = _write_diagnostics(page, config.browser_profile)
            raise RuntimeError(
                "Document links were detected, but none returned a PDF. "
                f"Local diagnostics were saved in {diagnostic_dir}."
            )
    write_download_manifest(manifest_path, documents)
    return documents
