from __future__ import annotations
from datetime import datetime
from pathlib import Path
from .config import ImportConfig, PaperlessConfig, rule_matches
from .manifest import (DownloadedDocument, clean_document_title, document_date_details,
                       document_date_from_filename)
from paperless_import_common.pdf_normalize import normalized_pdf_copy
from paperless_import_common.paperless import *  # noqa: F403
from paperless_import_common.paperless import _load_index, _write_index

from paperless_import_common.paperless import (
    _document_type_id_for, _correspondent_id_for, _filename_tag_ids_for,
    import_missing as _shared_import_missing,
)

def _document_date_for(
    path: Path,
    import_config: ImportConfig,
    document_year: int | None,
    title: str = "",
) -> tuple[str | None, str]:
    value, source = document_date_details(title)
    if value:
        return value, f"from title {source!r}"

    filename_value, filename_source = document_date_from_filename(path.name)
    if filename_value:
        return filename_value, (
            f"from filename fragment {filename_source!r} derived from title"
        )

    for rule in import_config.rules:
        if not rule.date or not rule_matches(rule, path.name, title):
            continue
        reasons = [
            "empty regex (matches every filename)"
            if rule.filename_pattern == ""
            else f"filename regex {rule.filename_pattern!r}"
        ]
        if rule.title_pattern:
            reasons.append(f"title regex {rule.title_pattern!r}")
        if document_year is None:
            return None, (
                f"rule date {rule.date!r}; {'; '.join(reasons)}; "
                "$Y unavailable because document year is unset"
            )
        rendered = rule.date.replace("$Y", str(document_year))
        try:
            value = datetime.strptime(rendered, "%d/%m/%Y").date().isoformat()
        except ValueError as exc:
            return None, (
                f"invalid rule date {rule.date!r} with $Y={document_year}: {exc}"
            )
        return value, (
            f"rule date {rule.date!r}; {'; '.join(reasons)}; $Y={document_year}"
        )

    if source:
        return None, (
            f"invalid date in title {source!r}; no matching fallback date rule"
        )
    return None, "no matching date rule or '(le DD/MM/YYYY, à HH:MM)' in title"

def import_missing(client, documents, paperless_config, import_config, dry_run=False):
    """Adapt tax titles/dates; shared core owns indexing, rules and importing."""
    return _shared_import_missing(
        client, documents, paperless_config, import_config, dry_run,
        title_cleaner=clean_document_title,
        date_resolver=_document_date_for,
        normalizer=normalized_pdf_copy,
    )
