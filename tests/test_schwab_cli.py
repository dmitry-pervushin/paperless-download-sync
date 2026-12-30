from paperless_import_common import source_import
import json

import httpx
import pikepdf
import pytest
import yaml

from paperless_import_common.paperless import PaperlessClient
from schwab_documents import cli
from schwab_documents.catalog import Candidate, Catalog
from schwab_documents.config import load_config


def test_dry_run_sync_calls_shared_import_without_browser_or_remote_writes(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text("paperless:\n  url: https://paperless.example\n", encoding="utf-8")
    with pikepdf.new() as document:
        document.add_blank_page()
        document.save(tmp_path / "source.pdf")
    with Catalog(tmp_path / ".state/catalog.sqlite3", tmp_path / "downloads") as catalog:
        catalog.store(Candidate("Equity - EXAMPLE", "Stock Statement (Corrected)", "2026-03-04", "one"),
                      tmp_path / "source.pdf")
        catalog.checkpoint(complete=True)
    monkeypatch.setenv("PAPERLESS_TOKEN", "test-token")
    requests = []

    def handler(request):
        requests.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"results": [], "next": None})

    def client_factory(settings):
        client = PaperlessClient(settings)
        client.client.close()
        client.client = httpx.Client(base_url=settings.url + "/", transport=httpx.MockTransport(handler))
        return client

    def no_browser(*args, **kwargs):
        raise AssertionError("dry-run must not open the browser")

    monkeypatch.setattr(source_import, "PaperlessClient", client_factory)
    monkeypatch.setattr(cli, "browser_page", no_browser)
    monkeypatch.setattr("schwab_documents.downloader.run", no_browser)
    assert cli.main(["--config", str(config), "--dry-run", "sync"]) == 0
    report = json.loads((tmp_path / "sync-report.json").read_text())
    assert report["results"][0]["action"] == "would_import"
    assert "Stock Statement (Corrected)" in report["results"][0]["detail"]
    assert "created=2026-03-04" in report["results"][0]["detail"]
    assert set(requests) == {"GET"}


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE", "PUT"])
def test_dry_run_transport_guard_blocks_writes(method):
    with pytest.raises(RuntimeError, match="blocked"):
        source_import.read_only_request(httpx.Request(method, "https://paperless.example/api/documents/"))


def test_config_rejects_nonlocal_browser_control_and_preserves_relative_paths(tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text("schwab:\n  cdp_url: http://192.0.2.1:9233\n")
    with pytest.raises(ValueError, match="127.0.0.1"):
        load_config(config)
    config.write_text("schwab:\n  download_dir: local-downloads\n")
    assert load_config(config).schwab.download_dir == tmp_path / "local-downloads"


def test_sync_does_not_import_previous_archive_after_download_failure(tmp_path, monkeypatch):
    config = tmp_path / "config.yaml"
    config.write_text("{}")

    def failed_download(*args, **kwargs):
        raise RuntimeError("new download failed")

    def no_paperless(*args, **kwargs):
        raise AssertionError("sync must stop after the failed download")

    monkeypatch.setattr("schwab_documents.downloader.run", failed_download)
    monkeypatch.setattr(source_import, "PaperlessClient", no_paperless)
    assert cli.main(["--config", str(config), "sync"]) == 1
