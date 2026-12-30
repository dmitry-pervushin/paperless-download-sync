from paperless_import_common import source_import
import json

import httpx
import pikepdf

from impots_paperless import cli
from impots_paperless.files import sha256_file
from impots_paperless.manifest import DownloadedDocument, write_download_manifest
from paperless_import_common.paperless import PaperlessClient
from paperless_import_common.pdf_normalize import normalized_pdf_copy


def test_tax_sync_after_split_imports_once_and_reuses_manifest_in_dry_run(tmp_path, monkeypatch):
    source = tmp_path / "downloads/tax.pdf"
    source.parent.mkdir()
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.docinfo["/Producer"] = "tax original"
        pdf.save(source)
    original = source.read_bytes()
    document = DownloadedDocument.create(
        source, sha256_file(source), "https://example.invalid",
        "Visualiser Avis (le 14/05/2023, à 12:54) (nouvelle fenêtre)", 2026,
    )
    normalized = normalized_pdf_copy(source, tmp_path / ".state/normalized")
    config = tmp_path / "config.yaml"
    config.write_text("paperless:\n  url: https://paperless.example\n", encoding="utf-8")
    monkeypatch.setenv("PAPERLESS_TOKEN", "test-token")
    uploads = []

    def handler(request):
        if request.method == "POST":
            uploads.append(request.read())
            return httpx.Response(200, json="task-1")
        assert request.method == "GET"
        if request.url.path == "/api/tasks/":
            return httpx.Response(200, json={"results": [{
                "status": "SUCCESS", "related_document": "42",
            }]})
        if request.url.path == "/api/documents/42/download/":
            return httpx.Response(200, content=normalized.path.read_bytes())
        assert request.url.path == "/api/documents/"
        return httpx.Response(200, json={
            "results": [{"id": 42, "modified": "unchanged"}] if uploads else [],
            "next": None,
        })

    def client_factory(settings):
        client = PaperlessClient(settings)
        client.client.close()
        client.client = httpx.Client(
            base_url=settings.url + "/", transport=httpx.MockTransport(handler),
        )
        return client

    def download(settings):
        write_download_manifest(settings.download_dir / "manifest.json", [document])
        return [document]

    monkeypatch.setattr(source_import, "PaperlessClient", client_factory)
    monkeypatch.setattr(cli, "download_all", download)
    args = ["--config", str(config), "sync"]
    assert cli.main(args) == 0
    result = json.loads((tmp_path / "sync-report.json").read_text())["results"][0]
    assert result["action"] == "imported"
    assert result["paperless_document_id"] == 42
    assert result["sha256"] == normalized.sha256
    assert b"2023-05-14" in uploads[0]
    assert b"Visualiser" not in uploads[0]
    assert b"12:54" not in uploads[0]
    assert cli.main(args) == 0
    assert len(uploads) == 1

    def no_browser(*args, **kwargs):
        raise AssertionError("dry-run must use the existing manifest")

    monkeypatch.setattr(cli, "download_all", no_browser)
    assert cli.main(["--config", str(config), "--dry-run", "sync"]) == 0
    assert len(uploads) == 1
    assert source.read_bytes() == original
