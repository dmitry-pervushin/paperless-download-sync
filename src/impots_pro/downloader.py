from __future__ import annotations

import hashlib
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, parse_qsl, urljoin, urlsplit, urlunsplit

from paperless_import_common.archive import DocumentArchive
from paperless_import_common.console import download_progress, safe_error
from paperless_import_common.pdf_capture import capture_pdf
from paperless_import_common.state import atomic_json

from .browser import browser_page, open_account
from .config import ProConfig


BASE = "/adelie2mapi/xhtml/"


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    path: str
    kind: str = "declarations"


SECTIONS = (
    Section("cfe", "Avis de CFE", BASE + "impots/cfe/avis_cfe.xhtml", "cfe"),
    Section("bic", "Déclaration BIC", BASE + "impots/rp/declarations/bic/en-ligne.xhtml"),
    Section("tva", "Déclaration TVA", BASE + "impots/tva/declarations_tva.xhtml"),
    Section("rcm", "Déclaration RCM", BASE + "impots/rcm/declarations_rcm.xhtml"),
    Section("cvae", "Déclaration CVAE", BASE + "impots/cvae/declarations_cvae.xhtml"),
    Section("cvae_releves", "Relevé CVAE", BASE + "impots/cvae/releves_cvae.xhtml"),
    Section("cfe_relances", "Relance CFE", BASE + "impots/cfe/avis_cfe_relances.xhtml"),
    Section("taxe_fonciere", "Avis de taxe foncière", BASE + "impots/tf/avisTaxeFonciere.xhtml"),
    Section("cessions", "Déclaration de cession de droits sociaux", BASE + "documents/declarations_cession_droits_soc.xhtml"),
    Section("urbanisme", "Lettre taxes d’urbanisme", BASE + "documents/lettre_info_calcul_taxes_urb.xhtml"),
    Section("cfe_archives", "Archives CFE", BASE + "transverse/dispatcher/dispatcherSortant.xhtml", "archives"),
)


@dataclass(frozen=True)
class Candidate:
    key: str
    title: str
    year: int | None
    created: str | None
    section: Section
    section_url: str
    page_number: int
    row_index: str
    column: int
    link_number: int
    details_url: str | None = None


def text(value: str) -> str:
    return " ".join(value.split())


def stable_url(url: str) -> str:
    value = urlsplit(url)
    return urlunsplit((value.scheme, value.netloc, value.path.split(";")[0], "", ""))


def trusted_url(url: str) -> bool:
    value = urlsplit(url)
    return (value.scheme == "https" and value.hostname == "cfspro.impots.gouv.fr"
            and value.port in (None, 443) and not value.username and not value.password
            and value.path.startswith(("/adelie2mapi/", "/webadelie/")))


def company(page) -> str:
    label = page.locator('[id="divSiren"]')
    if label.count() != 1:
        raise RuntimeError("Cannot identify the active enterprise; complete impots pro sign-in")
    value = re.sub(r"\D", "", label.inner_text())
    if len(value) != 9:
        raise RuntimeError("The active enterprise identifier is ambiguous")
    return value


def date_value(value: str) -> str | None:
    found = re.search(r"\b(\d{2}/\d{2}/20\d{2})\b", value)
    if found:
        try:
            return datetime.strptime(found[1], "%d/%m/%Y").date().isoformat()
        except ValueError:
            pass
    return None


def _goto(page, url: str, config: ProConfig, account: str | None = None) -> None:
    if not trusted_url(url):
        raise RuntimeError("Refusing a document navigation outside the professional tax service")
    response = page.goto(url, wait_until="domcontentloaded", timeout=config.timeout_seconds * 1000)
    if response is not None and response.status >= 400:
        raise RuntimeError(f"Professional tax service returned HTTP {response.status}")
    if not trusted_url(page.url):
        raise RuntimeError("Professional tax session expired; sign in again")
    if account is not None and not urlsplit(page.url).path.startswith("/webadelie/"):
        if company(page) != account:
            raise RuntimeError("The active enterprise changed during document download")


def _table(page):
    bodies = page.locator('tbody.ui-datatable-data[id$="_data"]')
    if not bodies.count():
        return None
    visible = [body for body in bodies.all() if body.is_visible()]
    return (visible or bodies.all())[0]


def _page_count(page, body) -> int:
    identity = body.get_attribute("id").removesuffix("_data")
    count = page.evaluate("""id => {
        const w = Object.values(window.PrimeFaces?.widgets || {}).find(w => w.id === id);
        return w?.getPaginator?.()?.cfg.pageCount ?? null;
    }""", identity)
    if count is None:
        if page.locator(f'[id={json.dumps(identity)}] .ui-paginator-next').count():
            raise RuntimeError("Cannot determine professional document pagination; refusing a partial archive")
        return 1
    return max(1, int(count))


def ensure_unfiltered(labels: list[str], values: list[str]) -> None:
    if any(text(label).casefold() not in {"", "tous", "toutes", "all"} for label in labels) or any(values):
        raise RuntimeError("Clear saved document table filters in Chrome before downloading the complete history")


def _next_page(page, body, config: ProConfig) -> None:
    before = body.locator('tr[data-ri]').first.get_attribute("data-ri")
    identity = body.get_attribute("id").removesuffix("_data")
    buttons = page.locator(f'[id={json.dumps(identity)}] .ui-paginator-next')
    buttons = [item for item in buttons.all()
               if item.is_visible() and "ui-state-disabled" not in (item.get_attribute("class") or "")]
    if not buttons:
        raise RuntimeError("Pagination ended before every declared document page was scanned")
    buttons[0].click()
    deadline = time.monotonic() + config.timeout_seconds
    while time.monotonic() < deadline:
        rows = body.locator('tr[data-ri]')
        if rows.count() and rows.first.get_attribute("data-ri") != before:
            return
        page.wait_for_timeout(100)
    raise TimeoutError("Professional document pagination did not advance")


def _table_pages(page, config: ProConfig):
    body = _table(page)
    if body is None:
        return
    identity = body.get_attribute("id").removesuffix("_data")
    table = page.locator(f'[id={json.dumps(identity)}]')
    labels = table.locator('thead select:not([name$="_rppDD"])').evaluate_all(
        '(items) => items.map(s => [...s.selectedOptions].map(o => o.textContent).join(" "))')
    values = table.locator('thead input.ui-column-filter:not([type="hidden"]):not([type="checkbox"])').evaluate_all(
        '(items) => items.map(e => e.value.trim())')
    ensure_unfiltered(labels, values)
    count = _page_count(page, body)
    if count > config.max_pages:
        raise RuntimeError("Professional document table exceeds max_pages")
    for number in range(count):
        yield number, body
        if number + 1 < count:
            _next_page(page, body, config)


def _row_links(row) -> list[dict]:
    return row.evaluate("""r => [...r.querySelectorAll(':scope > td')].flatMap((td, column) =>
        [...td.querySelectorAll('a')].map((a, number) => ({
            column, number, href: a.href, text: a.innerText.trim(),
            pdf: !!a.querySelector('img[src*="pdf"], img[src*="PDF"]'),
            submit: /jsfcljs|\\.submit\\s*\\(/.test(a.getAttribute('onclick') || ''),
            forbidden: /\\b(payer|effacer|supprimer)\\b/i.test(a.innerText + ' ' + a.title)
        })))""")


def parse_row(section: Section, section_url: str, account: str, page_number: int,
              row_index: str, cells: list[str], links: list[dict]) -> list[Candidate]:
    if not cells:
        return []
    value = cells[1] if section.kind == "cfe" and len(cells) > 1 else cells[0]
    year_match = re.search(r"\b(20\d{2})\b", value)
    year = int(year_match[1]) if year_match else None
    if year is None:
        raise RuntimeError(f"Cannot determine the document year in {section.key}")
    if section.kind == "cfe":
        if len(cells) < 10:
            raise RuntimeError("CFE document columns changed")
        selected = [link for link in links if link["column"] == 7
                    and link.get("submit") and not link.get("forbidden")]
        created = date_value(cells[8])
        identity = cells[6]
    else:
        selected = [link for link in links if not link.get("forbidden") and
                    ("/formulaires/" in urlsplit(link["href"]).path
                     or link["pdf"] or urlsplit(link["href"]).path.lower().endswith(".pdf"))]
        created = date_value(cells[6]) if len(cells) > 6 else None
        if created is None and len(cells) > 10:
            created = date_value(cells[10])
        identity = "|".join(cells)
    if not selected:
        raise RuntimeError(f"A {section.key} document row has no supported PDF or forms control")
    result = []
    for link in selected:
        if not trusted_url(link["href"]):
            raise RuntimeError("A professional document points outside the authorized tax service")
        forms = "/formulaires/" in urlsplit(link["href"]).path
        depot = parse_qs(urlsplit(link["href"]).query).get("idDepot", [identity])[0]
        key = hashlib.sha256(json.dumps([account, section.key, year, depot,
                                        link["column"], link["number"]]).encode()).hexdigest()
        title = f"{section.title} {year}"
        if section.kind == "cfe" and link["text"]:
            title += " — " + link["text"]
        result.append(Candidate(key, title, year, created, section, section_url,
                                page_number, row_index, link["column"], link["number"],
                                link["href"] if forms else None))
    return result


def discover(page, config: ProConfig, account: str) -> tuple[list[Candidate], dict[str, int]]:
    available = []
    requested = set(config.sections)
    if requested - {section.key for section in SECTIONS}:
        raise ValueError("Unknown impots_pro.sections value")
    for section in SECTIONS:
        if requested and section.key not in requested:
            continue
        links = page.locator('[id="menuForm:cfe_adresses_avis"]') if section.kind == "archives" else page.locator(f'a[href*="{section.path}"]')
        if links.count():
            available.append((section, urljoin(page.url, links.first.get_attribute("href"))))
        elif section.key in requested:
            raise RuntimeError(f"Requested professional section {section.key} is unavailable")
    if not available:
        raise RuntimeError("No supported document sections in the professional fiscal account")
    candidates, counts = [], {}
    for section, url in available:
        _goto(page, url, config, account)
        found = []
        if section.kind == "archives":
            empty = page.get_by_text(re.compile(r"aucune information n.a été trouvée", re.I))
            if not any(item.is_visible() for item in empty.all()):
                raise RuntimeError("Legacy CFE archives contain data in an unrecognized layout; refusing a partial archive")
        else:
            for number, body in _table_pages(page, config):
                for row in body.locator('tr[data-ri]').all():
                    cells = [text(value) for value in row.locator(":scope > td").all_text_contents()]
                    found.extend(parse_row(section, url, account, number, row.get_attribute("data-ri"), cells, _row_links(row)))
            if _table(page) is None:
                empty = page.get_by_text(re.compile(r"aucun|aucune|pas de document|n.a été trouvée", re.I))
                if not any(item.is_visible() for item in empty.all()):
                    raise RuntimeError(f"Unrecognized document list in professional section {section.key}")
        counts[section.key] = len(found)
        candidates.extend(found)
        print(f"{section.title}: {len(found)} document(s)", flush=True)
    if len({item.key for item in candidates}) != len(candidates):
        raise RuntimeError("Professional document discovery returned duplicate identities")
    return candidates, counts


def _source_id(control) -> str:
    identity = control.get_attribute("id")
    if identity:
        return identity
    keys = re.findall(r"['\"]((?:editForm|form):[^'\"]+)['\"]\s*:", control.get_attribute("onclick") or "")
    if len(set(keys)) != 1:
        raise RuntimeError("Cannot identify the exact professional PDF action")
    return keys[0]


def _post_matches(request, url: str, identity: str) -> bool:
    if request.method != "POST" or stable_url(request.url) != stable_url(url):
        return False
    values = parse_qs(request.post_data or "", keep_blank_values=True)
    return identity in values or values.get("javax.faces.source") == [identity]


def _capture_control(page, control, config: ProConfig):
    if re.search(r"\b(payer|effacer|supprimer)\b",
                 control.inner_text() + " " + (control.get_attribute("title") or ""), re.I) or control.locator(
                     'img[src*="supprimer"],img[src*="effacer"],img[src*="payer"]'
                 ).count():
        raise RuntimeError("Refusing a payment or deletion control in the document downloader")
    script = control.get_attribute("onclick")
    if script:
        identity = _source_id(control)
        current_url = page.url
        matches = lambda request: _post_matches(request, current_url, identity)
    else:
        url = urljoin(page.url, control.get_attribute("href") or "")
        if not trusted_url(url):
            raise RuntimeError("Invalid professional PDF link")
        def key(value):
            u = urlsplit(value)
            return u.scheme, u.netloc, u.path, sorted(parse_qsl(u.query, keep_blank_values=True))
        matches = lambda request: request.method == "GET" and key(request.url) == key(url)
    return capture_pdf(page, control.click, matches_request=matches,
                       timeout_seconds=config.timeout_seconds)


def _console_rows(page, config: ProConfig) -> list[dict]:
    result = []
    for number, body in _table_pages(page, config):
        for row in body.locator('tr[data-ri]').all():
            cells = [text(value) for value in row.locator(":scope > td").all_text_contents()]
            if len(cells) < 5:
                raise RuntimeError("Professional print console columns changed")
            result.append({"key": hashlib.sha256((cells[2] + "\0" + cells[3]).encode()).hexdigest(),
                           "status": cells[0], "title": cells[2], "page": number,
                           "index": row.get_attribute("data-ri")})
    return result


def _go_page(page, page_number: int, config: ProConfig):
    for _ in range(page_number):
        body = _table(page)
        if body is None:
            raise RuntimeError("Document table disappeared")
        _next_page(page, body, config)


def print_job_matches(title: str, account: str, year: int | None, forms: list[str]) -> bool:
    if not re.search(rf"\b{re.escape(account)}\b", title) or not re.search(rf"\b{year}\b", title):
        return False
    _, delimiter, listed = title.rpartition(":")
    if not delimiter:
        return False
    normalize = lambda value: re.sub(r"\s+", "", value).upper()
    actual = [normalize(value) for value in listed.split(";") if value.strip()]
    return Counter(actual) == Counter(normalize(value) for value in forms)


def print_forms(page, candidate: Candidate, config: ProConfig, account: str):
    _goto(page, candidate.details_url, config, account)
    console = page.locator('a').filter(has=page.locator('img[title="Demandes d\'impression"]'))
    if console.count() != 1:
        raise RuntimeError("Cannot locate the professional print console")
    console_url = urljoin(page.url, console.get_attribute("href"))
    _goto(page, console_url, config, account)
    existing = {row["key"] for row in _console_rows(page, config)}
    _goto(page, candidate.details_url, config, account)
    codes = []
    for _, body in _table_pages(page, config):
        rows = body.locator('tr[data-ri]')
        for row in rows.all():
            fields = row.locator(":scope > td").all_text_contents()
            code = text(fields[0])
            repetition = text(fields[2]) if len(fields) > 2 else ""
            if not code:
                raise RuntimeError("Cannot identify a printable declaration form")
            codes.append(code + (f"({repetition})" if repetition else ""))
        boxes = body.locator('input[type="checkbox"]')
        if not boxes.count():
            raise RuntimeError("Professional forms have no printable selection controls")
        control = page.get_by_title("Sélectionner tous les formulaires de la page", exact=True)
        if not all(box.is_checked() for box in boxes.all()):
            control.click()
        deadline = time.monotonic() + config.timeout_seconds
        while not all(box.is_checked() for box in boxes.all()):
            if time.monotonic() >= deadline:
                raise TimeoutError("The portal did not select all declaration forms")
            page.wait_for_timeout(100)
    if not codes:
        raise RuntimeError("The declaration has no printable forms")
    button = page.get_by_title("Editer les formulaires sélectionnés", exact=True)
    identity, current_url = _source_id(button), page.url
    with page.expect_response(lambda response: _post_matches(response.request, current_url, identity),
                              timeout=config.timeout_seconds * 1000) as queued:
        button.click()
    if queued.value.status != 200:
        raise RuntimeError("Professional declaration print request failed")
    deadline = time.monotonic() + config.print_timeout_seconds
    while time.monotonic() < deadline:
        _goto(page, console_url, config, account)
        matches = [row for row in _console_rows(page, config)
                   if row["key"] not in existing
                   and print_job_matches(row["title"], account, candidate.year, codes)]
        if len(matches) > 1:
            raise RuntimeError("Multiple new print jobs match one declaration")
        if matches:
            job = matches[0]
            if re.search(r"erreur|échou|echec|échec", job["status"], re.I):
                raise RuntimeError("The professional portal failed to generate the declaration PDF")
            if re.search(r"\bdisponible\b", job["status"], re.I):
                _goto(page, console_url, config, account)
                _go_page(page, job["page"], config)
                row = _table(page).locator(f'tr[data-ri={json.dumps(job["index"])}]')
                # Column 1 is Consult; column 4 is Delete and is never used.
                control = row.locator(":scope > td").nth(1).locator("a")
                if control.count() != 1:
                    raise RuntimeError("Cannot identify the generated declaration PDF")
                if not control.locator('img[src*="pdf"],img[src*="PDF"]').count():
                    raise RuntimeError("The print console PDF column changed; refusing another action")
                return _capture_control(page, control, config), codes
        page.wait_for_timeout(500)
    raise TimeoutError("The declaration print job did not become available in time")


def download_candidate(page, candidate: Candidate, config: ProConfig, account: str):
    if candidate.details_url:
        return print_forms(page, candidate, config, account)
    _goto(page, candidate.section_url, config, account)
    _go_page(page, candidate.page_number, config)
    row = _table(page).locator(f'tr[data-ri={json.dumps(candidate.row_index)}]')
    cells = [text(value) for value in row.locator(":scope > td").all_text_contents()]
    actual = parse_row(candidate.section, candidate.section_url, account, candidate.page_number,
                       candidate.row_index, cells, _row_links(row))
    if candidate.key not in {item.key for item in actual}:
        raise RuntimeError("Professional document row changed before its PDF could be downloaded")
    control = row.locator(":scope > td").nth(candidate.column).locator("a").nth(candidate.link_number)
    return _capture_control(page, control, config), []


def run(config: ProConfig, *, scan: bool = False) -> dict:
    report = {"source": "impots_pro", "state": "incomplete", "phase": "login",
              "seen": 0, "downloaded": 0, "unchanged": 0, "sections": {}}
    archive = DocumentArchive(config.download_dir, "impots_pro")
    try:
        with browser_page(config) as initial:
            page = open_account(initial, config)
            account = company(page)
            report["account_key"] = hashlib.sha256(account.encode()).hexdigest()[:16]
            report["phase"] = "discovery"
            candidates, report["sections"] = discover(page, config, account)
            report["seen"] = len(candidates)
            if not scan:
                report["phase"] = "download"
                for number, candidate in enumerate(candidates, 1):
                    pdf, forms = download_candidate(page, candidate, config, account)
                    _, new = archive.store(pdf.content, source_key=candidate.key,
                                           title=candidate.title, source_url=stable_url(candidate.section_url),
                                           year=candidate.year, created=candidate.created, account_key=account,
                                           metadata={"section": candidate.section.key, "forms": forms})
                    report["downloaded" if new else "unchanged"] += 1
                    download_progress(number, len(candidates), candidate.title,
                                      "saved" if new else "already downloaded")
                archive.checkpoint(complete=True, scope={"account_key": report["account_key"],
                                                        "sections": list(report["sections"])})
            report.update(state="complete", phase="finished")
    except BaseException as exc:
        report.update(error=type(exc).__name__, detail=safe_error(exc))
        raise
    finally:
        atomic_json(config.state_dir / ("scan-report.json" if scan else "download-report.json"), report)
    return report
