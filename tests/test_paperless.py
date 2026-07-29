import json
from pathlib import Path

import httpx

from impots_paperless.config import ImportConfig, PaperlessConfig
from impots_paperless.manifest import DownloadedDocument
from impots_paperless.paperless import (
    IndexedDocument,
    PaperlessClient,
    _load_index,
    _write_index,
)


def test_index_roundtrip(tmp_path: Path):
    path = tmp_path / "index.json"
    documents = {
        12: IndexedDocument(id=12, modified="2026-01-02T03:04:05Z", sha256="a" * 64)
    }
    _write_index(path, documents)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert _load_index(path) == documents


def test_pagination_uses_configured_https_origin(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        page = request.url.params.get("page")
        if page == "2":
            return httpx.Response(
                200,
                json={"results": [{"id": 2}], "next": None},
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "results": [{"id": 1}],
                "next": (
                    "http://paperless.example/api/documents/"
                    "?ordering=id&page=2&page_size=100"
                ),
            },
            request=request,
        )

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert [item["id"] for item in client.iter_documents()] == [1, 2]
    finally:
        client.close()

    assert requested_urls == [
        "https://paperless.example/api/documents/?page_size=100&ordering=id",
        (
            "https://paperless.example/api/documents/"
            "?ordering=id&page=2&page_size=100"
        ),
    ]


def test_resolve_existing_tag_by_name(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": 4, "name": "Archive"},
                    {"id": 17, "name": "Incoming"},
                ],
                "next": None,
            },
            request=request,
        )

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.resolve_tag_ids(("incoming",)) == (17,)
    finally:
        client.close()


def test_upload_uses_valid_multipart_with_repeated_tags(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    pdf = tmp_path / "tax.pdf"
    pdf.write_bytes(b"%PDF-1.7\nexample")
    request_body = b""
    content_type = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_body, content_type
        request_body = request.read()
        content_type = request.headers["content-type"]
        return httpx.Response(200, json="task-123", request=request)

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    document = DownloadedDocument(
        path=str(pdf),
        sha256="a" * 64,
        source_url="https://example.invalid/tax.pdf",
        title="Avis d'impôt",
        year=2026,
        downloaded_at="2026-07-29T00:00:00+00:00",
    )
    try:
        task_id = client.upload(
            document,
            ImportConfig(tag_ids=(2, 7)),
        )
    finally:
        client.close()

    assert task_id == "task-123"
    assert content_type.startswith("multipart/form-data; boundary=")
    assert request_body.count(b'name="tags"') == 2
    assert b"\r\n\r\n2\r\n" in request_body
    assert b"\r\n\r\n7\r\n" in request_body
    assert b'filename="tax.pdf"' in request_body
    assert b"%PDF-1.7\nexample" in request_body
