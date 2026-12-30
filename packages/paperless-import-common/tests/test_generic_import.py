import httpx

from paperless_import_common.config import ImportConfig, PaperlessConfig
from paperless_import_common.manifest import DownloadedDocument
from paperless_import_common.paperless import PaperlessClient


def test_generic_upload_keeps_parentheses_and_uses_explicit_source_date(tmp_path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "test-token")
    source = tmp_path / "statement.pdf"
    source.write_bytes(b"%PDF-1.7 example")
    document = DownloadedDocument(
        path=str(source), sha256="hash", source_url="https://example.invalid",
        title="Statement (Corrected)", year=2026, downloaded_at="2026-01-01",
        created="2026-02-03",
    )
    requests = []

    def handler(request):
        requests.append(request.read())
        return httpx.Response(200, json="task-1")

    with PaperlessClient(PaperlessConfig(token_env="TEST_PAPERLESS_TOKEN")) as client:
        client.client.close()
        client.client = httpx.Client(base_url="https://example.invalid/", transport=httpx.MockTransport(handler))
        assert client.upload(document, ImportConfig()) == "task-1"
    assert b"Statement (Corrected)" in requests[0]
    assert b"2026-02-03" in requests[0]
