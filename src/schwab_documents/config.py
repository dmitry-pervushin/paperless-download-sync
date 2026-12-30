from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from paperless_import_common.browser import ChromeConfig, load_browser_config

from paperless_import_common.config import AppConfig as CommonConfig, load_config as load_common


@dataclass(frozen=True)
class Selectors:
    account: str = "#account-selector"
    account_options: str = "#account-selector-list a"
    date_range: str = "#date-range-select-id"
    date_from: str = '#md-default-datepicker-from-date-input'
    date_to: str = '#md-default-datepicker-to-date-input'
    categories: str = "#chip-buttons button"
    search: str = '#statements-documents-panel button:text-is("Search")'
    results: str = '#statements-documents-panel sdps-table[sdps-id="responsive-table"]'
    rows: str = 'sdps-table-row'
    download: str = 'button[aria-label*="Download PDF"], a[aria-label*="Download PDF"], a:has-text("PDF"), button:has-text("PDF")'
    next_page: str = '#pagination-next-link, button[aria-label="Go to next page"], button:has-text("Next"), a:has-text("Next")'
    page_range: str = "p.sdps-text-caption-1"
    empty: str = 'text=/No (documents|statements|results)( were)? found|No documents available/i'
    busy: str = '[aria-busy="true"], [role="progressbar"]'


@dataclass(frozen=True)
class SchwabConfig:
    browser_profile: Path
    download_dir: Path
    legacy_catalog: Path
    state_dir: Path = Path(".state")
    statements_url: str = "https://client.schwab.com/retail/accounts/statements/"
    login_url: str = "https://schwab.com/nvidia"
    cdp_url: str = "http://127.0.0.1:9233"
    chrome_executable: str = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    headless: bool = False
    login_timeout_seconds: int = 900
    timeout_seconds: int = 45
    max_pages: int = 1000
    date_range_label: str = "Last 10 years"
    accounts: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    selectors: Selectors = field(default_factory=Selectors)
    browser: ChromeConfig | None = None


@dataclass(frozen=True)
class AppConfig:
    common: CommonConfig
    schwab: SchwabConfig


def load_config(path: str | Path) -> AppConfig:
    path = Path(path).expanduser().resolve()
    common = load_common(path, source="schwab")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    section = raw.get("schwab", {})
    if not isinstance(section, dict):
        raise ValueError("schwab must be a mapping")

    def local(value):
        p = Path(value).expanduser()
        return p.resolve() if p.is_absolute() else (path.parent / p).resolve()

    selectors = section.get("selectors", {})
    if not isinstance(selectors, dict):
        raise ValueError("schwab.selectors must be a mapping")
    url = section.get("statements_url", SchwabConfig.statements_url)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname != "client.schwab.com" or parts.username or parts.password:
        raise ValueError("statements_url must be an HTTPS client.schwab.com URL")
    login_url = str(section.get("login_url", SchwabConfig.login_url))
    login = urlsplit(login_url)
    if login.scheme != "https" or not (login.hostname == "schwab.com" or (login.hostname or "").endswith(".schwab.com")):
        raise ValueError("login_url must be an HTTPS Schwab URL")
    browser = load_browser_config(raw, path.parent, section, default_profile=".state/schwab-browser-cdp")
    cdp_url = browser.cdp_url
    cdp = urlsplit(cdp_url)
    if cdp.scheme != "http" or cdp.hostname != "127.0.0.1" or not cdp.port or cdp.username or cdp.password:
        raise ValueError("cdp_url must use http://127.0.0.1 with an explicit local port")
    for key in ("accounts", "categories"):
        if not isinstance(section.get(key, []), list):
            raise ValueError(f"schwab.{key} must be a list")
    numbers = {name: int(section.get(name, default)) for name, default in
               (("login_timeout_seconds", 900), ("timeout_seconds", 45), ("max_pages", 1000))}
    if any(value <= 0 for value in numbers.values()):
        raise ValueError("Timeouts and max_pages must be positive")
    # The former catalog option only locates a database for one-time read-only migration.
    legacy_catalog = section.get("catalog")
    default_state = Path(legacy_catalog).parent if legacy_catalog else Path(".state")
    state_dir = local(section.get("state_dir", default_state))
    legacy_path = local(legacy_catalog) if legacy_catalog else state_dir / "catalog.sqlite3"
    return AppConfig(common, SchwabConfig(
        browser_profile=browser.profile,
        download_dir=local(section.get("download_dir", "downloads")),
        legacy_catalog=legacy_path,
        state_dir=state_dir,
        statements_url=url,
        login_url=login_url,
        cdp_url=cdp_url,
        chrome_executable=browser.executable,
        headless=browser.headless,
        date_range_label=str(section.get("date_range_label", "Last 10 years")),
        accounts=tuple(str(x) for x in section.get("accounts", [])),
        categories=tuple(str(x) for x in section.get("categories", [])),
        selectors=Selectors(**selectors), browser=browser, **numbers,
    ))
