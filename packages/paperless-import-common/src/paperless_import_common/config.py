from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date as calendar_date
from pathlib import Path
from typing import Any

import yaml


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
class ImportRule:
    filename_pattern: str
    document_type: str = ""
    correspondent_name: str = ""
    tags: tuple[str, ...] = field(default_factory=tuple)
    title_pattern: str = ""
    date: str = ""


@dataclass(frozen=True)
class ImportConfig:
    tag_ids: tuple[int, ...] = field(default_factory=tuple)
    correspondent_id: int = 0
    document_type_id: int = 0
    rules: tuple[ImportRule, ...] = field(default_factory=tuple)
    update_existing_metadata: bool = False
    wait_for_tasks: bool = True
    task_timeout_seconds: int = 600
    normalized_dir: Path = Path(".state/normalized")


def rule_matches(rule: ImportRule, filename: str, title: str = "") -> bool:
    if re.search(rule.filename_pattern, filename, flags=re.IGNORECASE) is None:
        return False
    return not rule.title_pattern or re.search(
        rule.title_pattern, title, flags=re.IGNORECASE
    ) is not None


def _resolved(base: Path, value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


def _section(data: dict[str, Any], name: str) -> dict[str, Any]:
    section = data.get(name, {})
    if not isinstance(section, dict):
        raise ValueError(f"{name!r} must be a YAML mapping")
    return section


def _rules(section: dict[str, Any]) -> tuple[ImportRule, ...]:
    if "filename_rules" in section:
        raise ValueError(
            "import.filename_rules was renamed to import.rules; "
            "rule.pattern was renamed to rule.filename_pattern"
        )
    raw_rules = section.get("rules", [])
    if not isinstance(raw_rules, list):
        raise ValueError("import.rules must be a YAML list")
    rules: list[ImportRule] = []
    for number, raw_rule in enumerate(raw_rules, 1):
        if not isinstance(raw_rule, dict):
            raise ValueError(f"import.rules[{number}] must be a mapping")
        if "pattern" in raw_rule:
            raise ValueError(
                f"import.rules[{number}].pattern was renamed to filename_pattern"
            )
        if "filename_pattern" not in raw_rule:
            raise ValueError(f"import.rules[{number}].filename_pattern is required")
        filename_pattern = str(raw_rule.get("filename_pattern", "")).strip()
        document_type = str(raw_rule.get("document_type", "")).strip()
        correspondent_name = str(raw_rule.get("correspondent_name", "")).strip()
        title_pattern = str(raw_rule.get("title_pattern", "")).strip()
        rule_date = str(raw_rule.get("date", "")).strip()
        raw_tags = raw_rule.get("tags", [])
        if not isinstance(raw_tags, list):
            raise ValueError(f"import.rules[{number}].tags must be a list")
        tags = tuple(
            str(value).strip() for value in raw_tags if str(value).strip()
        )
        if not document_type and not correspondent_name and not tags and not rule_date:
            raise ValueError(
                f"import.rules[{number}] must set correspondent_name, "
                "document_type, tags, or date"
            )
        if rule_date:
            match = re.fullmatch(r"(\d{2})/(\d{2})/\$Y", rule_date)
            if match is None:
                raise ValueError(
                    f"import.rules[{number}].date must use DD/MM/$Y format"
                )
            day, month = (int(value) for value in match.groups())
            try:
                calendar_date(2000, month, day)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid import.rules[{number}].date {rule_date!r}: {exc}"
                ) from exc
        try:
            re.compile(filename_pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(
                f"Invalid filename_pattern {filename_pattern!r}: {exc}"
            ) from exc
        try:
            if title_pattern:
                re.compile(title_pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(
                f"Invalid title_pattern {title_pattern!r}: {exc}"
            ) from exc
        rules.append(
            ImportRule(
                filename_pattern=filename_pattern,
                document_type=document_type,
                correspondent_name=correspondent_name,
                tags=tags,
                title_pattern=title_pattern,
                date=rule_date,
            )
        )
    return tuple(rules)


@dataclass(frozen=True)
class AppConfig:
    paperless: PaperlessConfig
    import_: ImportConfig
    base_dir: Path
    manifest_path: Path
    report_path: Path | None = None
    source: str | None = None
    source_sections: bool = False


def load_config(path: str | Path, *, source: str | None = None) -> AppConfig:
    config_path = Path(path).expanduser().resolve()
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("YAML configuration root must be a mapping")
    base = config_path.parent
    paperless = _section(data, "paperless")
    imports = _section(data, "import")
    # Legacy files contain ImportConfig options directly under import. New files
    # contain one mapping per source. Never fall back to another source's rules.
    options = set(ImportConfig.__dataclass_fields__) | {"report_path", "tag_names", "correspondent_name", "filename_rules"}
    nested = any(key not in options for key in imports)
    if nested:
        if options.intersection(imports):
            raise ValueError("Do not mix flat import options with import.<source> sections")
        for key, value in imports.items():
            if not isinstance(value, dict):
                raise ValueError(f"import.{key} must be a mapping")
        if source is not None and source not in imports:
            raise ValueError(f"Missing import.{source} configuration")
        import_data = imports[source] if source is not None else {}
    else:
        import_data = imports
    source_name = "impots" if source == "impots_particuliers" and source not in data else source
    source_data = _section(data, source_name) if source_name else _section(data, "impots")
    default_manifest = str(Path(source_data.get("download_dir", "downloads")) / "manifest.json")
    manifest_path = _resolved(base, source_data.get("manifest_path", data.get("manifest_path", default_manifest)))
    default_report = f".state/reports/{source}.json" if nested and source else "sync-report.json"
    removed = [name for name in ("tag_names", "correspondent_name") if name in import_data]
    if removed:
        raise ValueError("Removed import option(s): " + ", ".join(removed) + ". Move names into import.rules.")
    return AppConfig(
        paperless=PaperlessConfig(
            url=str(paperless.get("url", "http://localhost:8000")).rstrip("/"),
            token_env=str(paperless.get("token_env", "PAPERLESS_TOKEN")),
            verify_tls=bool(paperless.get("verify_tls", True)),
            index_cache=_resolved(base, paperless.get("index_cache", "paperless-index.json")),
            request_timeout_seconds=int(paperless.get("request_timeout_seconds", 120)),
        ),
        import_=ImportConfig(
            normalized_dir=_resolved(base, import_data.get("normalized_dir", ".state/normalized")),
            tag_ids=tuple(int(value) for value in import_data.get("tag_ids", [])),
            correspondent_id=int(import_data.get("correspondent_id", 0)),
            document_type_id=int(import_data.get("document_type_id", 0)),
            rules=_rules(import_data),
            update_existing_metadata=bool(import_data.get("update_existing_metadata", False)),
            wait_for_tasks=bool(import_data.get("wait_for_tasks", True)),
            task_timeout_seconds=int(import_data.get("task_timeout_seconds", 600)),
        ), base_dir=base, manifest_path=manifest_path,
        report_path=_resolved(base, import_data.get("report_path", default_report)),
        source=source, source_sections=nested,
    )
