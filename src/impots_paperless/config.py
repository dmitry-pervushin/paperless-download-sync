from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path

import yaml

from paperless_import_common.browser import ChromeConfig, load_browser_config

from paperless_import_common.config import (
    AppConfig as CommonConfig, ImportConfig, ImportRule, PaperlessConfig, rule_matches,
    _resolved, _section, load_config as load_common_config,
)


@dataclass(frozen=True)
class ImpotsConfig:
    browser_profile: Path = Path(".state/impots-browser")
    download_dir: Path = Path("downloads")
    headless: bool = False
    login_timeout_seconds: int = 900
    browser: ChromeConfig | None = None


@dataclass(frozen=True)
class AppConfig(CommonConfig):
    impots: ImpotsConfig = field(default_factory=ImpotsConfig)


def load_config(path: str | Path) -> AppConfig:
    common = load_common_config(path, source="impots_particuliers")
    config_path = Path(path).expanduser().resolve()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if "impots_particuliers" in data and "impots" in data:
        raise ValueError("Use either impots_particuliers or legacy impots, not both")
    impots = _section(data, "impots_particuliers" if "impots_particuliers" in data else "impots")
    base = common.base_dir
    browser = load_browser_config(data, base, impots, default_profile=".state/impots-browser")
    return AppConfig(
        impots=ImpotsConfig(
            browser_profile=browser.profile,
            download_dir=_resolved(base, impots.get("download_dir", "downloads")),
            headless=browser.headless,
            login_timeout_seconds=int(impots.get("login_timeout_seconds", 900)),
            browser=browser,
        ),
        **{item.name: getattr(common, item.name) for item in fields(CommonConfig)},
    )
