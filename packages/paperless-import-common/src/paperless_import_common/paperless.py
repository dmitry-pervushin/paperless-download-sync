from __future__ import annotations

import hashlib
import json
import re
import tempfile
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator
from urllib.parse import urlsplit

import httpx

from .config import ImportConfig, PaperlessConfig, rule_matches
from .console import bright_blue, gray, progress, yellow
from .manifest import DownloadedDocument
from .pdf_compare import EXACT_CONTENT, PdfDocument, compare_pdf_content


@dataclass
class IndexedDocument:
    id: int
    modified: str
    sha256: str


@dataclass
class ImportResult:
    path: str
    sha256: str
    action: str
    task_id: str | None = None
    paperless_document_id: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class DuplicateGroup:
    sha256: str
    document_ids: tuple[int, ...]


@dataclass(frozen=True)
class OriginalFilenameDuplicateGroup:
    original_file_name: str
    document_ids: tuple[int, ...]


@dataclass(frozen=True)
class ArchiveSerialMaximum:
    range_start: int
    range_end: int
    archive_serial_number: int
    document_id: int
    title: str


@dataclass(frozen=True)
class NormalizedDuplicateGroup:
    sha256: str | None
    document_ids: tuple[int, ...]
    original_file_names: tuple[str, ...]
    comparison_reason: str = EXACT_CONTENT


@dataclass(frozen=True)
class NormalizedDuplicateReport:
    candidate_groups: int
    candidate_documents: int
    duplicate_groups: tuple[NormalizedDuplicateGroup, ...]
    failures: tuple[str, ...]


class PaperlessClient:
    def __init__(self, config: PaperlessConfig):
        self.config = config
        self.client = httpx.Client(
            base_url=config.url + "/",
            headers={
                "Authorization": f"Token {config.token()}",
                "Accept": "application/json; version=10",
            },
            verify=config.verify_tls,
            timeout=config.request_timeout_seconds,
            follow_redirects=True,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "PaperlessClient":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _json(self, response: httpx.Response) -> Any:
        response.raise_for_status()
        return response.json()

    def check(self) -> None:
        progress(f"Connecting to Paperless at {self.config.url}")
        response = self.client.get("api/documents/", params={"page_size": 1})
        response.raise_for_status()

    def iter_documents(self) -> Iterator[dict[str, Any]]:
        url: str | None = "api/documents/?page_size=100&ordering=id"
        while url:
            payload = self._json(self.client.get(url))
            for item in payload.get("results", []):
                yield item
            next_url = payload.get("next")
            if next_url:
                # Paperless installations behind a reverse proxy sometimes
                # generate pagination links with an incorrect http scheme.
                # Keep only the API path/query and use the configured base URL.
                parts = urlsplit(str(next_url))
                url = f"{parts.path.lstrip('/')}?{parts.query}"
            else:
                url = None

    def iter_tags(self) -> Iterator[dict[str, Any]]:
        yield from self._iter_named_objects("tags")

    def _iter_named_objects(self, endpoint: str) -> Iterator[dict[str, Any]]:
        url: str | None = f"api/{endpoint}/?page_size=100&ordering=name"
        while url:
            payload = self._json(self.client.get(url))
            for item in payload.get("results", []):
                yield item
            next_url = payload.get("next")
            if next_url:
                parts = urlsplit(str(next_url))
                url = f"{parts.path.lstrip('/')}?{parts.query}"
            else:
                url = None

    def resolve_named_ids(
        self, endpoint: str, kind: str, names: tuple[str, ...]
    ) -> dict[str, int]:
        if not names:
            return {}
        progress(f"Fetching Paperless {kind} IDs for {len(names)} configured name(s)")
        objects_by_name = {
            str(item.get("name", "")).casefold(): int(item["id"])
            for item in self._iter_named_objects(endpoint)
            if item.get("id") is not None and item.get("name")
        }
        missing = [name for name in names if name.casefold() not in objects_by_name]
        if missing:
            raise RuntimeError(
                f"Existing Paperless {kind}(s) not found: " + ", ".join(missing)
            )
        return {name: objects_by_name[name.casefold()] for name in names}

    def resolve_tag_ids(self, names: tuple[str, ...]) -> tuple[int, ...]:
        resolved = self.resolve_named_ids("tags", "tag", names)
        return tuple(resolved[name] for name in names)

    def resolve_correspondent_id(self, name: str) -> int:
        return self.resolve_named_ids(
            "correspondents", "correspondent", (name,)
        )[name]

    def resolve_document_type_ids(self, names: tuple[str, ...]) -> dict[str, int]:
        return self.resolve_named_ids("document_types", "document type", names)

    def hash_original(self, document_id: int) -> str:
        digest = hashlib.sha256()
        with self.client.stream(
            "GET", f"api/documents/{document_id}/download/?original=true"
        ) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                digest.update(chunk)
        return digest.hexdigest()

    def download_original(self, document_id: int, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with self.client.stream(
            "GET", f"api/documents/{document_id}/download/?original=true"
        ) as response:
            response.raise_for_status()
            with destination.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)

    def upload(
        self,
        document: DownloadedDocument,
        import_config: ImportConfig,
        document_type_id: int | None = None,
        source_path: Path | None = None,
        created: str | None = None,
    ) -> str:
        original_path = Path(document.path)
        path = source_path or original_path
        fields: list[tuple[str, tuple[None, str]]] = [
            ("title", (None, document.import_title))
        ]
        document_created = created or document.import_created
        if document_created:
            fields.append(("created", (None, document_created)))
        if import_config.correspondent_id:
            fields.append(
                ("correspondent", (None, str(import_config.correspondent_id)))
            )
        effective_document_type_id = (
            import_config.document_type_id
            if document_type_id is None
            else document_type_id
        )
        if effective_document_type_id:
            fields.append(
                ("document_type", (None, str(effective_document_type_id)))
            )
        for tag_id in import_config.tag_ids:
            fields.append(("tags", (None, str(tag_id))))
        with path.open("rb") as handle:
            response = self.client.post(
                "api/documents/post_document/",
                files=[
                    *fields,
                    ("document", (original_path.name, handle, "application/pdf")),
                ],
            )
        payload = self._json(response)
        if isinstance(payload, str):
            return payload
        if isinstance(payload, dict):
            for key in ("task_id", "id", "uuid"):
                if payload.get(key):
                    return str(payload[key])
        raise RuntimeError(
            f"Paperless accepted the upload but returned no task ID: {payload!r}"
        )

    def update_metadata(
        self,
        document_id: int,
        correspondent_id: int = 0,
        document_type_id: int = 0,
        add_tag_ids: tuple[int, ...] = (),
        created: str | None = None,
    ) -> None:
        fields: dict[str, Any] = {}
        if correspondent_id:
            fields["correspondent"] = correspondent_id
        if document_type_id:
            fields["document_type"] = document_type_id
        if created:
            fields["created"] = created
        if add_tag_ids:
            document = self._json(self.client.get(f"api/documents/{document_id}/"))
            existing_tag_ids = tuple(int(value) for value in document.get("tags", []))
            fields["tags"] = list(dict.fromkeys((*existing_tag_ids, *add_tag_ids)))
        if fields:
            self._json(
                self.client.patch(f"api/documents/{document_id}/", json=fields)
            )

    def delete_document(self, document_id: int) -> None:
        response = self.client.delete(f"api/documents/{document_id}/")
        response.raise_for_status()

    def wait_for_task(
        self, task_id: str, timeout_seconds: int
    ) -> tuple[str, int | None, str]:
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            payload = self._json(
                self.client.get("api/tasks/", params={"task_id": task_id})
            )
            results = payload.get("results", payload)
            if isinstance(results, dict):
                results = [results]
            if results:
                task = results[0]
                status = str(task.get("status", "")).upper()
                if status in {"SUCCESS", "FAILURE"}:
                    document_id = task.get("related_document")
                    if isinstance(document_id, str) and document_id.isdigit():
                        document_id = int(document_id)
                    return (
                        status,
                        document_id if isinstance(document_id, int) else None,
                        str(task.get("result") or task.get("status") or ""),
                    )
            time.sleep(2)
        return "TIMEOUT", None, f"Task did not finish in {timeout_seconds}s"


def _load_index(path: Path) -> dict[int, IndexedDocument]:
    if not path.exists():
        return {}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return {
        int(item["id"]): IndexedDocument(**item)
        for item in payload.get("documents", [])
    }


def _write_index(path: Path, documents: dict[int, IndexedDocument]) -> None:
    payload = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "documents": [asdict(item) for item in documents.values()],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def build_exact_index(
    client: PaperlessClient, cache_path: Path,
    *, documents_out: list[dict[str, Any]] | None = None,
) -> dict[str, int]:
    cached = _load_index(cache_path)
    current: dict[int, IndexedDocument] = {}
    progress("Fetching the Paperless document list for the SHA-256 index")
    for number, item in enumerate(client.iter_documents(), 1):
        if documents_out is not None:
            documents_out.append({key: item.get(key) for key in (
                "id", "title", "original_file_name",
            )})
        document_id = int(item["id"])
        modified = str(item.get("modified", ""))
        previous = cached.get(document_id)
        if previous and previous.modified == modified:
            current[document_id] = previous
            continue
        progress(
            f"[{number}] Fetching original PDF hash for "
            f"Paperless document {document_id}"
        )
        digest = client.hash_original(document_id)
        current[document_id] = IndexedDocument(document_id, modified, digest)
        if number % 10 == 0:
            _write_index(cache_path, current | {
                key: value for key, value in cached.items() if key not in current
            })
    _write_index(cache_path, current)
    return {item.sha256: item.id for item in current.values()}


def _candidate_filename(value: str) -> str:
    path = Path(value.strip())
    return (re.sub(r"-[0-9a-f]{10}$", "", path.stem, flags=re.I)
            + path.suffix).casefold()


def _matching_normalized_original(
    client, document, normalized, candidates, indexed, cache_dir,
    normalized_dir, title_cleaner, normalizer, comparison_profiles=None,
) -> tuple[int, str] | None:
    """Use names to select candidates, then apply shared PDF comparison."""
    from .files import sha256_file
    from .pdf_normalize import normalize_document_text

    title = normalize_document_text(title_cleaner(document.title))
    filename = _candidate_filename(Path(document.path).name)
    for candidate in candidates:
        remote_title = normalize_document_text(
            title_cleaner(str(candidate.get("title") or ""))
        )
        remote_filename = _candidate_filename(str(candidate.get("original_file_name") or ""))
        if not ((title and title == remote_title)
                or (filename and filename == remote_filename)):
            continue
        document_id = int(candidate["id"])
        raw_hash = indexed[document_id].sha256
        if not re.fullmatch(r"[0-9a-f]{64}", raw_hash):
            raise RuntimeError(f"Invalid original SHA-256 for Paperless document {document_id}")
        cache_dir.mkdir(parents=True, exist_ok=True)
        original = cache_dir / f"{raw_hash}.pdf"
        if not original.exists() or sha256_file(original) != raw_hash:
            with tempfile.NamedTemporaryFile(dir=cache_dir, suffix=".pdf", delete=False) as handle:
                temporary = Path(handle.name)
            try:
                client.download_original(document_id, temporary)
                if sha256_file(temporary) != raw_hash:
                    raise RuntimeError(
                        f"Original SHA-256 changed for Paperless document {document_id}"
                    )
                temporary.replace(original)
            finally:
                temporary.unlink(missing_ok=True)
        remote = normalizer(original, normalized_dir)
        if (remote.sha256 == normalized.sha256
                and remote.path.read_bytes() == normalized.path.read_bytes()):
            return document_id, EXACT_CONTENT
        reason = compare_pdf_content(
            PdfDocument(normalized.path, document.title, Path(document.path).name),
            PdfDocument(remote.path, str(candidate.get("title") or ""),
                        str(candidate.get("original_file_name") or "")),
            profiles=comparison_profiles,
        )
        if reason:
            return document_id, reason
    return None


def find_exact_duplicates(
    client: PaperlessClient, cache_path: Path
) -> list[DuplicateGroup]:
    build_exact_index(client, cache_path)
    documents_by_hash: dict[str, list[int]] = {}
    for document in _load_index(cache_path).values():
        documents_by_hash.setdefault(document.sha256, []).append(document.id)
    return [
        DuplicateGroup(sha256, tuple(sorted(document_ids)))
        for sha256, document_ids in sorted(documents_by_hash.items())
        if len(document_ids) > 1
    ]


def find_original_filename_duplicates(
    documents: Iterable[dict[str, Any]],
) -> list[OriginalFilenameDuplicateGroup]:
    groups: dict[str, tuple[str, list[int]]] = {}
    for document in documents:
        original_file_name = str(document.get("original_file_name") or "").strip()
        if not original_file_name:
            continue
        key = original_file_name.casefold()
        if key not in groups:
            groups[key] = (original_file_name, [])
        groups[key][1].append(int(document["id"]))
    return [
        OriginalFilenameDuplicateGroup(name, tuple(sorted(document_ids)))
        for name, document_ids in (
            groups[key] for key in sorted(groups)
        )
        if len(document_ids) > 1
    ]


def documents_matching_original_filenames(
    documents: Iterable[dict[str, Any]], filenames: Iterable[str]
) -> list[dict[str, Any]]:
    wanted = {name.strip().casefold() for name in filenames if name.strip()}
    return sorted(
        (
            document
            for document in documents
            if str(document.get("original_file_name") or "").strip().casefold()
            in wanted
        ),
        key=lambda document: int(document["id"]),
    )


def find_normalized_duplicates(
    client: PaperlessClient,
    normalized_dir: Path,
    source_dir: Path,
    *,
    comparison_profiles=None,
) -> NormalizedDuplicateReport:
    from .pdf_normalize import candidate_document_groups, normalize_pdf

    progress("Fetching Paperless documents for normalized duplicate candidates")
    candidates = candidate_document_groups(client.iter_documents())
    duplicate_groups: list[NormalizedDuplicateGroup] = []
    failures: list[str] = []
    normalized_dir.mkdir(parents=True, exist_ok=True)
    source_dir.mkdir(parents=True, exist_ok=True)

    total = sum(len(group) for group in candidates)
    processed = 0
    for candidate_group in candidates:
        by_content: list[list[tuple[dict[str, Any], PdfDocument, str]]] = []
        comparison_reasons: list[str] = []
        for document in candidate_group:
            processed += 1
            document_id = int(document["id"])
            source = source_dir / f"{document_id}.pdf"
            normalized = normalized_dir / f"{document_id}.pdf"
            try:
                progress(
                    f"[{processed}/{total}] Downloading and normalizing "
                    f"Paperless document {document_id}"
                )
                client.download_original(document_id, source)
                result = normalize_pdf(source, normalized)
                pdf = PdfDocument(normalized, str(document.get("title") or ""),
                                  str(document.get("original_file_name") or ""))
                entry = (document, pdf, result.sha256)
                for index, group in enumerate(by_content):
                    _, representative, digest = group[0]
                    reason = EXACT_CONTENT if result.sha256 == digest else compare_pdf_content(
                        pdf, representative, profiles=comparison_profiles,
                    )
                    if reason:
                        group.append(entry)
                        if reason != EXACT_CONTENT:
                            comparison_reasons[index] = reason
                        break
                else:
                    by_content.append([entry])
                    comparison_reasons.append(EXACT_CONTENT)
                print(
                    f"[{processed}/{total}] normalized Paperless document "
                    f"{document_id} ({result.page_count} page(s))"
                )
            except Exception as exc:
                failures.append(f"document {document_id}: {exc}")
            finally:
                source.unlink(missing_ok=True)

        for group, reason in zip(by_content, comparison_reasons):
            if len(group) < 2:
                continue
            documents = [document for document, _, _ in group]
            hashes = {digest for _, _, digest in group}
            duplicate_groups.append(
                NormalizedDuplicateGroup(
                    sha256=next(iter(hashes)) if len(hashes) == 1 else None,
                    document_ids=tuple(sorted(int(item["id"]) for item in documents)),
                    original_file_names=tuple(
                        str(item.get("original_file_name") or "")
                        for item in sorted(documents, key=lambda item: int(item["id"]))
                    ),
                    comparison_reason=reason,
                )
            )

    duplicate_groups.sort(key=lambda group: group.document_ids)
    return NormalizedDuplicateReport(
        candidate_groups=len(candidates),
        candidate_documents=total,
        duplicate_groups=tuple(duplicate_groups),
        failures=tuple(failures),
    )


def max_archive_serial_numbers(
    documents: Iterable[dict[str, Any]],
) -> list[ArchiveSerialMaximum]:
    maxima: dict[int, ArchiveSerialMaximum] = {}
    for document in documents:
        raw_number = document.get("archive_serial_number")
        if raw_number in (None, ""):
            continue
        try:
            number = int(raw_number)
        except (TypeError, ValueError):
            continue
        if number < 0:
            continue
        range_start = number // 1000 * 1000
        current = maxima.get(range_start)
        if current is None or number > current.archive_serial_number:
            maxima[range_start] = ArchiveSerialMaximum(
                range_start=range_start,
                range_end=range_start + 999,
                archive_serial_number=number,
                document_id=int(document["id"]),
                title=str(document.get("title", "")),
            )
    return [maxima[key] for key in sorted(maxima)]


def write_sync_report(path: Path, results: list[ImportResult]) -> None:
    payload = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "results": [asdict(item) for item in results],
    }
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def write_deletion_report(
    path: Path,
    matches: list[dict[str, Any]],
    deleted_ids: list[int],
    failures: list[str],
    applied: bool,
    declined_ids: list[int] | None = None,
) -> None:
    metadata_keys = (
        "id",
        "original_file_name",
        "title",
        "created",
        "added",
        "modified",
        "archive_serial_number",
        "correspondent",
        "document_type",
        "tags",
    )
    payload = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "applied": applied,
        "matches": [
            {key: document.get(key) for key in metadata_keys} for document in matches
        ],
        "deleted_ids": deleted_ids,
        "declined_ids": declined_ids or [],
        "failures": failures,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _document_type_id_for(
    path: Path,
    import_config: ImportConfig,
    resolved_ids: dict[str, int],
    title: str = "",
) -> tuple[int, tuple[str, str] | None]:
    for rule in import_config.rules:
        if rule.document_type and rule_matches(rule, path.name, title):
            return resolved_ids[rule.document_type], (
                rule.filename_pattern,
                rule.document_type,
            )
    return import_config.document_type_id, None

def _correspondent_id_for(
    path: Path,
    import_config: ImportConfig,
    resolved_ids: dict[str, int],
    default_id: int,
    title: str = "",
) -> tuple[int, tuple[str, str] | None]:
    for rule in import_config.rules:
        if rule.correspondent_name and rule_matches(rule, path.name, title):
            return resolved_ids[rule.correspondent_name], (
                rule.filename_pattern,
                rule.correspondent_name,
            )
    return default_id, None

def _filename_tag_ids_for(
    path: Path,
    import_config: ImportConfig,
    resolved_ids: dict[str, int],
    title: str = "",
) -> tuple[tuple[int, ...], tuple[str, ...]]:
    names: list[str] = []
    matched_patterns: list[str] = []
    for rule in import_config.rules:
        if rule_matches(rule, path.name, title):
            matched_patterns.append(rule.filename_pattern)
            names.extend(rule.tags)
    unique_names = tuple(dict.fromkeys(names))
    return (
        tuple(resolved_ids[name] for name in unique_names),
        tuple(matched_patterns),
    )


def _document_date_for(path, import_config, document_year, title=""):
    for rule in import_config.rules:
        if rule.date and rule_matches(rule, path.name, title):
            if document_year is None:
                return None, "document year is unset"
            try:
                value = datetime.strptime(rule.date.replace("$Y", str(document_year)), "%d/%m/%Y").date().isoformat()
            except ValueError as exc:
                return None, f"invalid fallback date: {exc}"
            return value, f"rule date {rule.date!r}; $Y={document_year}"
    return None, "no explicit date or matching fallback rule"


def import_missing(
    client: PaperlessClient,
    documents: list[DownloadedDocument],
    paperless_config: PaperlessConfig,
    import_config: ImportConfig,
    dry_run: bool = False,
    *,
    title_cleaner=None,
    date_resolver=None,
    normalizer=None,
    comparison_profiles=None,
) -> list[ImportResult]:
    if title_cleaner is None:
        title_cleaner = lambda value: value
    if date_resolver is None:
        date_resolver = _document_date_for
    if normalizer is None:
        from paperless_import_common.pdf_normalize import normalized_pdf_copy
        normalizer = normalized_pdf_copy
    rule_tag_names = tuple(
        dict.fromkeys(
            tag for rule in import_config.rules for tag in rule.tags
        )
    )
    tag_ids_by_name = client.resolve_named_ids("tags", "tag", rule_tag_names)
    tag_names_by_id = {value: name for name, value in tag_ids_by_name.items()}
    correspondent_names = tuple(
        dict.fromkeys(
            rule.correspondent_name
            for rule in import_config.rules
            if rule.correspondent_name
        )
    )
    correspondent_ids = client.resolve_named_ids(
        "correspondents", "correspondent", correspondent_names
    )
    default_correspondent_id = import_config.correspondent_id
    type_names = tuple(
        dict.fromkeys(
            rule.document_type
            for rule in import_config.rules
            if rule.document_type
        )
    )
    document_type_ids = client.resolve_document_type_ids(type_names)
    effective_import_config = replace(
        import_config,
        tag_ids=import_config.tag_ids,
        correspondent_id=default_correspondent_id,
    )
    remote_documents: list[dict[str, Any]] = []
    existing_hashes = build_exact_index(
        client, paperless_config.index_cache, documents_out=remote_documents,
    )
    indexed_documents = _load_index(paperless_config.index_cache)
    match_reasons: dict[str, str] = {}
    results: list[ImportResult] = []
    for number, document in enumerate(documents, 1):
        path = Path(document.path)
        print(f"\n[{number}/{len(documents)}] {yellow(path.name)}")
        if not path.exists():
            results.append(
                ImportResult(
                    document.path,
                    document.sha256,
                    "error",
                    detail="Downloaded file is missing",
                )
            )
            print("  status: local file is missing")
            continue
        try:
            progress(f"  Normalizing {path.name}")
            normalized = normalizer(path, import_config.normalized_dir)
        except Exception as exc:
            results.append(
                ImportResult(
                    document.path,
                    document.sha256,
                    "error",
                    detail=f"PDF normalization failed: {exc}",
                )
            )
            print(f"  status: PDF normalization failed: {exc}")
            continue
        normalized_source = "cached copy" if normalized.cache_hit else "new copy"
        print(
            f"  normalized: {normalized.sha256} "
            f"({normalized.page_count} page(s), {normalized_source})"
        )
        existing_id = existing_hashes.get(normalized.sha256)
        match_reason = match_reasons.get(normalized.sha256, EXACT_CONTENT)
        if existing_id is None:
            try:
                match = _matching_normalized_original(
                    client, document, normalized, remote_documents,
                    indexed_documents,
                    paperless_config.index_cache.parent / "paperless-originals",
                    import_config.normalized_dir, title_cleaner, normalizer, comparison_profiles,
                )
            except Exception as exc:
                results.append(ImportResult(
                    document.path, normalized.sha256, "error",
                    detail=f"Existing PDF comparison failed: {exc}",
                ))
                print(f"  status: existing PDF comparison failed: {exc}")
                continue
            if match is not None:
                existing_id, match_reason = match
                existing_hashes[normalized.sha256] = existing_id
                match_reasons[normalized.sha256] = match_reason
        correspondent_id, matched_correspondent = _correspondent_id_for(
            path,
            effective_import_config,
            correspondent_ids,
            default_correspondent_id,
            document.title,
        )
        document_type_id, matched_type = _document_type_id_for(
            path, effective_import_config, document_type_ids, document.title
        )
        document_created, date_reason = date_resolver(
            path, effective_import_config, document.year, document.title,
        )
        if document.import_created:
            document_created = document.import_created
            # Source-specific resolvers keep their explanatory date provenance.
            if date_resolver is _document_date_for:
                date_reason = "explicit source document date"
        filename_tag_ids, _ = _filename_tag_ids_for(
            path, effective_import_config, tag_ids_by_name, document.title
        )
        document_import_config = replace(
            effective_import_config,
            correspondent_id=correspondent_id,
            tag_ids=tuple(
                dict.fromkeys((*effective_import_config.tag_ids, *filename_tag_ids))
            ),
        )
        correspondent_label = (
            matched_correspondent[1]
            if matched_correspondent
            else (f"<ID {correspondent_id}>" if correspondent_id else "unset")
        )
        document_type_label = (
            matched_type[1]
            if matched_type
            else (
                f"<ID {document_type_id}>" if document_type_id else "unset"
            )
        )
        tag_labels = tuple(
            tag_names_by_id.get(tag_id, f"<ID {tag_id}>")
            for tag_id in document_import_config.tag_ids
        )
        tag_reasons: dict[int, list[str]] = {}

        def add_tag_reason(tag_id: int, reason: str) -> None:
            reasons = tag_reasons.setdefault(tag_id, [])
            if reason not in reasons:
                reasons.append(reason)

        for tag_id in import_config.tag_ids:
            add_tag_reason(tag_id, "import.tag_ids")
        for rule in import_config.rules:
            if not rule_matches(rule, path.name, document.title):
                continue
            reasons = [
                "empty regex (matches every filename)"
                if rule.filename_pattern == ""
                else f"filename regex {rule.filename_pattern!r}"
            ]
            if rule.title_pattern:
                reasons.append(f"title regex {rule.title_pattern!r}")
            reason = "; ".join(reasons)
            for name in rule.tags:
                add_tag_reason(tag_ids_by_name[name], reason)

        if existing_id is None:
            print("  status: not found in Paperless")
        else:
            print(
                gray(
                    f"  status: already exists in Paperless as document "
                    f"{existing_id} ({match_reason})"
                )
            )
        print(f"  title: {title_cleaner(document.title)}")
        if matched_correspondent:
            correspondent_pattern, _ = matched_correspondent
            correspondent_reason = (
                "empty regex (matches every filename)"
                if correspondent_pattern == ""
                else f"filename regex {correspondent_pattern!r}"
            )
        elif correspondent_id:
            correspondent_reason = "import.correspondent_id"
        else:
            correspondent_reason = "no matching rule"
        correspondent_display = (
            bright_blue(correspondent_label)
            if correspondent_id
            else correspondent_label
        )
        print(f"  correspondent: {correspondent_display} — {correspondent_reason}")
        if matched_type:
            type_pattern, _ = matched_type
            type_reason = (
                "empty regex (matches every filename)"
                if type_pattern == ""
                else f"filename regex {type_pattern!r}"
            )
        elif document_type_id:
            type_reason = "import.document_type_id"
        else:
            type_reason = "no matching rule"
        document_type_display = (
            bright_blue(document_type_label)
            if document_type_id
            else document_type_label
        )
        print(f"  type: {document_type_display} — {type_reason}")
        if document_created:
            print(f"  date: {bright_blue(document_created)} — {date_reason}")
        else:
            print(f"  date: unset — {date_reason}")
        if document_import_config.tag_ids:
            print("  tags:")
            for tag_id, label in zip(document_import_config.tag_ids, tag_labels):
                reasons = "; ".join(tag_reasons.get(tag_id, ["unknown source"]))
                print(f"    - {bright_blue(label)} — {reasons}")
        else:
            print("  tags: none — no matching rule")
        if existing_id is not None:
            if import_config.update_existing_metadata and (
                correspondent_id
                or document_type_id
                or document_import_config.tag_ids
                or document_created
            ):
                if dry_run:
                    results.append(
                        ImportResult(
                            document.path,
                            normalized.sha256,
                            "would_update",
                            paperless_document_id=existing_id,
                            detail=(
                                f"Would update metadata on PDF match ({match_reason}); "
                                f"correspondent={correspondent_label!r}; "
                                f"document_type={document_type_label!r}; "
                                f"tags={tag_labels!r}"
                                + f"; created={document_created or 'unset'}"
                            ),
                        )
                    )
                    print(
                        f"  action: would update metadata on Paperless document "
                        f"{existing_id}"
                    )
                    continue
                client.update_metadata(
                    existing_id,
                    correspondent_id=correspondent_id,
                    document_type_id=document_type_id,
                    add_tag_ids=document_import_config.tag_ids,
                    created=document_created,
                )
                results.append(
                    ImportResult(
                        document.path,
                        normalized.sha256,
                        "updated",
                        paperless_document_id=existing_id,
                        detail=f"Metadata updated on PDF match in Paperless ({match_reason})",
                    )
                )
                print(f"  action: updated Paperless document {existing_id}")
                continue
            results.append(
                ImportResult(
                    document.path,
                    normalized.sha256,
                    "skipped",
                    paperless_document_id=existing_id,
                    detail=f"PDF already exists in Paperless ({match_reason})",
                )
            )
            print("  action: skipped")
            continue
        if dry_run:
            metadata = [
                f"title={title_cleaner(document.title)!r}",
                f"created={document_created or 'unset'}",
                f"correspondent={correspondent_label!r}",
                f"document_type={document_type_label!r}",
                f"tags={tag_labels!r}",
            ]
            results.append(
                ImportResult(
                    document.path,
                    normalized.sha256,
                    "would_import",
                    detail=(
                        "No exact normalized PDF content match; would upload normalized "
                        "PDF; " + ", ".join(metadata)
                    ),
                )
            )
            print("  action: would import")
            continue
        progress("  Uploading normalized PDF to Paperless")
        task_id = client.upload(
            document,
            document_import_config,
            document_type_id=document_type_id,
            source_path=normalized.path,
            created=document_created,
        )
        result = ImportResult(
            document.path, normalized.sha256, "uploaded", task_id=task_id
        )
        if import_config.wait_for_tasks:
            progress(f"  Waiting for Paperless task {task_id}")
            status, paperless_id, detail = client.wait_for_task(
                task_id, import_config.task_timeout_seconds
            )
            result.paperless_document_id = paperless_id
            result.detail = detail
            result.action = "imported" if status == "SUCCESS" else status.lower()
        results.append(result)
        if result.action == "imported" and result.paperless_document_id:
            existing_hashes[normalized.sha256] = result.paperless_document_id
        print(f"  action: {result.action}")
    return results
