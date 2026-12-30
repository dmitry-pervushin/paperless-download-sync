from paperless_import_common import source_import
import json

import httpx
import pikepdf
import pytest
import yaml

from impots_paperless import cli as tax_cli
from impots_paperless.files import sha256_file
from impots_paperless.manifest import DownloadedDocument, write_download_manifest
from paperless_import import cli
from paperless_import_common.paperless import PaperlessClient
from paperless_import_common.pdf_normalize import normalized_pdf_copy
from schwab_documents import cli as bank_cli
from schwab_documents.catalog import Candidate, Catalog
from impots_pro import cli as pro_cli


def config_file(tmp_path):
    path = tmp_path / "config.yaml"
    data = {
        "paperless": {"url": "https://paperless.example"},
        "impots_particuliers": {"download_dir": "tax"},
        "schwab": {"download_dir": "bank"},
        "import": {
            "impots_particuliers": {"rules": [{"filename_pattern": "", "correspondent_name": "Tax office", "tags": ["tax"]}]},
            "schwab": {"rules": [{"filename_pattern": "", "correspondent_name": "Charles Schwab", "tags": ["bank"]}]},
        },
    }
    path.write_text(yaml.safe_dump(data))
    return path, data


def write_pdf(path, width):
    path.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.new() as document:
        document.add_blank_page(page_size=(width, 300))
        document.save(path)


@pytest.mark.parametrize("command", ["sync", "import"])
def test_both_sources_use_the_shared_config_without_crossing_metadata_or_reports(tmp_path, monkeypatch, command):
    path, _ = config_file(tmp_path)
    tax_pdf = tmp_path / "tax/tax.pdf"
    write_pdf(tax_pdf, 200)
    tax_document = DownloadedDocument.create(
        tax_pdf, sha256_file(tax_pdf), "https://example.invalid",
        "Avis (le 14/05/2023, à 12:54)", 2026,
    )
    write_download_manifest(tmp_path / "tax/manifest.json", [tax_document])
    bank_pdf = tmp_path / "temporary.pdf"
    write_pdf(bank_pdf, 250)
    with Catalog(tmp_path / ".state/catalog.sqlite3", tmp_path / "bank") as catalog:
        catalog.store(Candidate("Equity - EXAMPLE", "Statement (Corrected)", "2026-03-04", "one"), bank_pdf)
        catalog.checkpoint(complete=True)
    normalized_tax = normalized_pdf_copy(tax_pdf, tmp_path / ".state/normalized")
    methods = []

    def handler(request):
        methods.append(request.method)
        assert request.method == "GET"
        endpoint = request.url.path
        if endpoint == "/api/documents/11/download/":
            return httpx.Response(200, content=normalized_tax.path.read_bytes())
        objects = {
            "/api/documents/": [{"id": 11, "modified": "unchanged"}],
            "/api/tags/": [{"id": 3, "name": "tax"}, {"id": 4, "name": "bank"}],
            "/api/correspondents/": [{"id": 1, "name": "Tax office"}, {"id": 2, "name": "Charles Schwab"}],
        }
        assert endpoint in objects
        return httpx.Response(200, json={"results": objects[endpoint], "next": None})

    def factory(settings):
        client = PaperlessClient(settings)
        client.client.close()
        client.client = httpx.Client(base_url=settings.url + "/", transport=httpx.MockTransport(handler))
        return client

    def no_browser(*args, **kwargs):
        raise AssertionError("dry-run must use the existing manifests")

    monkeypatch.setenv("PAPERLESS_TOKEN", "test-token")
    monkeypatch.setattr(source_import, "PaperlessClient", factory)
    monkeypatch.setattr(tax_cli, "download_all", no_browser)
    monkeypatch.setattr("schwab_documents.downloader.run", no_browser)
    assert cli.main(["--config", str(path), "--source", "all", "--dry-run", command]) == 0
    tax = json.loads((tmp_path / ".state/reports/impots_particuliers.json").read_text())["results"]
    bank = json.loads((tmp_path / ".state/reports/schwab.json").read_text())["results"]
    assert tax[0]["action"] == "skipped"
    assert bank[0]["action"] == "would_import"
    assert "Charles Schwab" in bank[0]["detail"]
    assert "('bank',)" in bank[0]["detail"]
    assert "Tax office" not in bank[0]["detail"]
    assert "created=2026-03-04" in bank[0]["detail"]
    assert set(methods) == {"GET"}


def test_missing_source_rules_fail_before_any_source_executes(tmp_path, monkeypatch):
    path, data = config_file(tmp_path)
    del data["import"]["schwab"]
    path.write_text(yaml.safe_dump(data))

    def must_not_run(*args):
        raise AssertionError("all configs must be validated before the first source runs")

    monkeypatch.setattr(tax_cli, "main", must_not_run)
    assert cli.main(["--config", str(path), "--source", "all", "--dry-run", "import"]) == 1


def test_source_is_required_for_import():
    with pytest.raises(SystemExit) as exc:
        cli.main(["import"])
    assert exc.value.code == 2


def test_all_includes_configured_pro_source_without_requiring_it_in_old_configs(tmp_path, monkeypatch):
    path, data = config_file(tmp_path)
    data['impots_pro'] = {'download_dir':'pro'}
    data['import']['impots_pro'] = {'rules':[]}
    path.write_text(yaml.safe_dump(data))
    called=[]
    for name, adapter in [('impots_particuliers',tax_cli),('schwab',bank_cli),('impots_pro',pro_cli)]:
        monkeypatch.setattr(adapter,'main',lambda args,name=name: called.append(name) or 0)
    assert cli.main(['--config',str(path),'--source','all','--dry-run','download'])==0
    assert called==['impots_particuliers','schwab','impots_pro']


def test_all_validates_pro_rules_before_running_any_source(tmp_path, monkeypatch):
    path,data=config_file(tmp_path)
    data['impots_pro'] = {'download_dir':'pro'}
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setattr(tax_cli,'main',lambda *_:pytest.fail('must validate pro before starting download'))
    assert cli.main(['--config',str(path),'--source','all','download'])==1


def test_all_sources_cannot_reuse_one_legacy_flat_rule_set(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("import:\n  rules: []\n")

    def must_not_run(*args):
        raise AssertionError("a flat rule set must not be applied to multiple sources")

    monkeypatch.setattr(tax_cli, "main", must_not_run)
    assert cli.main(["--config", str(path), "--source", "all", "--dry-run", "import"]) == 1
