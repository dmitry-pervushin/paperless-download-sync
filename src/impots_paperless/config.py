from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ImpotsConfig:
    browser_profile: Path = Path(".state/impots-browser")
    download_dir: Path = Path("downloads")
    headless: bool = False
    login_timeout_seconds: int = 900


@dataclass(frozen=True)
class PaperlessConfig:
    url: str = "http://localhost:8000"
    token_env: str = "PAPERLESS_TOKEN"
    verify_tls: bool = True
    index_cache: Path = Path("paperless-index.json")
    request_timeout_seconds: int = 120

    def token(self) -> str:
        value = os.environ.get(self.token_env, "").strip()
        if not value:
            raise ValueError(
                f"Environment variable {self.token_env} is empty. "
                "Create a Paperless API token and export it locally."
            )
        return value


@dataclass(frozen=True)
class ImportConfig:
    tag_ids: tuple[int, ...] = field(default_factory=tuple)
    tag_names: tuple[str, ...] = field(default_factory=tuple)
    correspondent_id: int = 0
    document_type_id: int = 0
    wait_for_tasks: bool = True
    task_timeout_seconds: int = 600


@dataclass(frozen=True)
class AppConfig:
    impots: ImpotsConfig
    paperless: PaperlessConfig
    import_: ImportConfig
    base_dir: Path


def _resolved(base: Path, value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    section = data.get(name, {})
    if not isinstance(section, dict):
        raise ValueError(f"[{name}] must be a TOML table")
    return section


def load_config(path: str | Path) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    with config_path.open("rb") as handle:
        data = tomllib.load(handle)
    base = config_path.parent
    impots = _section(data, "impots")
    paperless = _section(data, "paperless")
    import_data = _section(data, "import")
    return AppConfig(
        impots=ImpotsConfig(
            browser_profile=_resolved(
                base, impots.get("browser_profile", ".state/impots-browser")
            ),
            download_dir=_resolved(base, impots.get("download_dir", "downloads")),
            headless=bool(impots.get("headless", False)),
            login_timeout_seconds=int(impots.get("login_timeout_seconds", 900)),
        ),
        paperless=PaperlessConfig(
            url=str(paperless.get("url", "http://localhost:8000")).rstrip("/"),
            token_env=str(paperless.get("token_env", "PAPERLESS_TOKEN")),
            verify_tls=bool(paperless.get("verify_tls", True)),
            index_cache=_resolved(
                base, paperless.get("index_cache", "paperless-index.json")
            ),
            request_timeout_seconds=int(
                paperless.get("request_timeout_seconds", 120)
            ),
        ),
        import_=ImportConfig(
            tag_ids=tuple(int(value) for value in import_data.get("tag_ids", [])),
            tag_names=tuple(
                str(value).strip()
                for value in import_data.get("tag_names", [])
                if str(value).strip()
            ),
            correspondent_id=int(import_data.get("correspondent_id", 0)),
            document_type_id=int(import_data.get("document_type_id", 0)),
            wait_for_tasks=bool(import_data.get("wait_for_tasks", True)),
            task_timeout_seconds=int(
                import_data.get("task_timeout_seconds", 600)
            ),
        ),
        base_dir=base,
    )
