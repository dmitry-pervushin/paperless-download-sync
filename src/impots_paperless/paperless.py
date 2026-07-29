from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

import httpx

from .config import ImportConfig, PaperlessConfig
from .manifest import DownloadedDocument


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
        url: str | None = "api/tags/?page_size=100&ordering=name"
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

    def resolve_tag_ids(self, names: tuple[str, ...]) -> tuple[int, ...]:
        if not names:
            return ()
        tags_by_name = {
            str(tag.get("name", "")).casefold(): int(tag["id"])
            for tag in self.iter_tags()
            if tag.get("id") is not None and tag.get("name")
        }
        missing = [name for name in names if name.casefold() not in tags_by_name]
        if missing:
            raise RuntimeError(
                "Existing Paperless tag(s) not found: " + ", ".join(missing)
            )
        return tuple(tags_by_name[name.casefold()] for name in names)

    def hash_original(self, document_id: int) -> str:
        digest = hashlib.sha256()
        with self.client.stream(
            "GET", f"api/documents/{document_id}/download/?original=true"
        ) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes():
                digest.update(chunk)
        return digest.hexdigest()

    def upload(
        self, document: DownloadedDocument, import_config: ImportConfig
    ) -> str:
        path = Path(document.path)
        fields: list[tuple[str, tuple[None, str]]] = [
            ("title", (None, document.title))
        ]
        if import_config.correspondent_id:
            fields.append(
                ("correspondent", (None, str(import_config.correspondent_id)))
            )
        if import_config.document_type_id:
            fields.append(
                ("document_type", (None, str(import_config.document_type_id)))
            )
        for tag_id in import_config.tag_ids:
            fields.append(("tags", (None, str(tag_id))))
        with path.open("rb") as handle:
            response = self.client.post(
                "api/documents/post_document/",
                files=[
                    *fields,
                    ("document", (path.name, handle, "application/pdf")),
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
    client: PaperlessClient, cache_path: Path
) -> dict[str, int]:
    cached = _load_index(cache_path)
    current: dict[int, IndexedDocument] = {}
    remote = list(client.iter_documents())
    print(f"Indexing {len(remote)} Paperless documents (cached files are skipped).")
    for number, item in enumerate(remote, 1):
        document_id = int(item["id"])
        modified = str(item.get("modified", ""))
        previous = cached.get(document_id)
        if previous and previous.modified == modified:
            current[document_id] = previous
            continue
        digest = client.hash_original(document_id)
        current[document_id] = IndexedDocument(document_id, modified, digest)
        if number % 10 == 0:
            _write_index(cache_path, current | {
                key: value for key, value in cached.items() if key not in current
            })
        print(f"[{number}/{len(remote)}] indexed Paperless document {document_id}")
    _write_index(cache_path, current)
    return {item.sha256: item.id for item in current.values()}


def import_missing(
    client: PaperlessClient,
    documents: list[DownloadedDocument],
    paperless_config: PaperlessConfig,
    import_config: ImportConfig,
) -> list[ImportResult]:
    named_tag_ids = client.resolve_tag_ids(import_config.tag_names)
    effective_import_config = replace(
        import_config,
        tag_ids=tuple(dict.fromkeys((*import_config.tag_ids, *named_tag_ids))),
    )
    if effective_import_config.tag_ids:
        labels = [
            f"{name} (ID {tag_id})"
            for name, tag_id in zip(import_config.tag_names, named_tag_ids)
        ]
        labels.extend(
            f"ID {tag_id}"
            for tag_id in import_config.tag_ids
            if tag_id not in named_tag_ids
        )
        print("Tags for new imports: " + ", ".join(labels))
    existing_hashes = build_exact_index(client, paperless_config.index_cache)
    results: list[ImportResult] = []
    for number, document in enumerate(documents, 1):
        path = Path(document.path)
        if not path.exists():
            results.append(
                ImportResult(
                    document.path,
                    document.sha256,
                    "error",
                    detail="Downloaded file is missing",
                )
            )
            continue
        existing_id = existing_hashes.get(document.sha256)
        if existing_id is not None:
            results.append(
                ImportResult(
                    document.path,
                    document.sha256,
                    "skipped",
                    paperless_document_id=existing_id,
                    detail="Exact original already exists in Paperless",
                )
            )
            print(f"[{number}/{len(documents)}] skip existing {path.name}")
            continue
        task_id = client.upload(document, effective_import_config)
        result = ImportResult(
            document.path, document.sha256, "uploaded", task_id=task_id
        )
        if import_config.wait_for_tasks:
            status, paperless_id, detail = client.wait_for_task(
                task_id, import_config.task_timeout_seconds
            )
            result.paperless_document_id = paperless_id
            result.detail = detail
            result.action = "imported" if status == "SUCCESS" else status.lower()
        results.append(result)
        if result.action == "imported" and result.paperless_document_id:
            existing_hashes[document.sha256] = result.paperless_document_id
        print(f"[{number}/{len(documents)}] {result.action} {path.name}")
    return results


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
