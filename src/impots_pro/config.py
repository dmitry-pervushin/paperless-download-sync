from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from paperless_import_common.browser import ChromeConfig, load_browser_config
from paperless_import_common.config import AppConfig as CommonConfig, load_config as load_common


@dataclass(frozen=True)
class ProConfig:
    browser: ChromeConfig
    download_dir: Path
    state_dir: Path
    login_url: str = "https://cfspro.impots.gouv.fr"
    login_timeout_seconds: int = 900
    timeout_seconds: int = 45
    print_timeout_seconds: int = 180
    max_pages: int = 1000
    sections: tuple[str, ...] = ()


@dataclass(frozen=True)
class AppConfig:
    pro: ProConfig
    common: CommonConfig


def load_config(path: str | Path) -> AppConfig:
    path = Path(path).expanduser().resolve()
    common = load_common(path, source="impots_pro")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    section = raw.get("impots_pro", {})
    if not isinstance(section, dict):
        raise ValueError("impots_pro must be a mapping")
    login = str(section.get("login_url", ProConfig.login_url))
    url = urlsplit(login)
    if (url.scheme != "https" or url.hostname != "cfspro.impots.gouv.fr"
            or url.username or url.password or url.port not in (None, 443)):
        raise ValueError("impots_pro.login_url must be an HTTPS cfspro.impots.gouv.fr URL")
    sections = section.get("sections", [])
    if not isinstance(sections, list) or any(not isinstance(value, str) for value in sections):
        raise ValueError("impots_pro.sections must be a list of section names")
    options = {name: int(section.get(name, default)) for name, default in (
        ("login_timeout_seconds", 900), ("timeout_seconds", 45),
        ("print_timeout_seconds", 180), ("max_pages", 1000),
    )}
    if any(value <= 0 for value in options.values()):
        raise ValueError("impots_pro timeouts and max_pages must be positive")

    def local(value):
        p = Path(value).expanduser()
        return p.resolve() if p.is_absolute() else (path.parent / p).resolve()

    return AppConfig(ProConfig(
        browser=load_browser_config(raw, path.parent), login_url=login,
        download_dir=local(section.get("download_dir", "downloads/impots_pro")),
        state_dir=local(section.get("state_dir", ".state/impots_pro")),
        sections=tuple(sections), **options,
    ), common)
