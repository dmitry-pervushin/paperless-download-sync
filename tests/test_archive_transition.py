import contextlib
import hashlib
import io
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pikepdf
import pytest

from impots_paperless import cli as tax_cli, downloader as tax_downloader
from impots_paperless.config import ImpotsConfig
from impots_paperless.manifest import DownloadedDocument
from paperless_import_common import source_import
from paperless_import_common.config import load_config as common_config
from paperless_import_common.manifest import checked_download_manifest
from schwab_documents.catalog import Candidate, Catalog


def pdf_bytes(label='old'):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Contents = pdf.make_stream(f'BT ({label}) Tj ET'.encode())
        output = io.BytesIO()
        pdf.save(output)
        return output.getvalue()


def test_legacy_tax_manifest_is_read_without_rewriting_originals_or_manifest(tmp_path):
    raw = pdf_bytes()
    pdf = tmp_path / 'tax.pdf'
    pdf.write_bytes(raw)
    document = DownloadedDocument.create(pdf, hashlib.sha256(raw).hexdigest(), '',
                                         'Visualiser Avis (le 14/05/2023, à 12:54)', 2023)
    old_item = asdict(document)
    old_item.pop('created')
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'version': 1, 'documents': [old_item]}))
    before = manifest.read_bytes()
    with pytest.raises(RuntimeError, match='incomplete'):
        checked_download_manifest(manifest)
    result = checked_download_manifest(manifest, document_type=DownloadedDocument,
                                       allow_legacy=True, source='impots_particuliers')
    assert result[0].import_title == 'Avis'
    assert result[0].import_created == '2023-05-14'
    assert manifest.read_bytes() == before
    assert pdf.read_bytes() == raw


def test_schwab_migration_reads_legacy_database_once_and_keeps_paths_and_versions(tmp_path, monkeypatch):
    db_path = tmp_path / 'catalog.sqlite3'
    candidate = Candidate('account', 'Statement (Corrected)', '2026-03-04', 'one')
    originals = []
    with sqlite3.connect(db_path) as db:
        db.execute('CREATE TABLE artifacts (source_key TEXT, sha256 TEXT, path TEXT, metadata TEXT, downloaded_at TEXT)')
        for number in range(2):
            raw = pdf_bytes(str(number))
            path = tmp_path / f'version-{number}.pdf'
            path.write_bytes(raw)
            originals.append((path, raw))
            db.execute('INSERT INTO artifacts VALUES (?,?,?,?,?)', (
                candidate.key, hashlib.sha256(raw).hexdigest(), str(path),
                json.dumps(asdict(candidate)), '2026-03-04',
            ))
    # The former JSON manifest used paths as source keys, unlike SQLite.
    directory = tmp_path / 'downloads'
    directory.mkdir()
    old_documents = [asdict(DownloadedDocument.create(path, hashlib.sha256(raw).hexdigest(), '',
                                                     candidate.title, 2026, candidate.created))
                     for path, raw in originals]
    (directory / 'manifest.json').write_text(json.dumps({
        'version': 2, 'complete': True, 'documents': old_documents,
        'sources': {str(path): asdict(candidate) for path, _ in originals},
    }))
    database_before = db_path.read_bytes()
    archive = Catalog(db_path, directory)
    assert archive.status()['documents'] == 1
    assert len(archive.documents) == 2
    archive.checkpoint(complete=True)
    documents = checked_download_manifest(archive.manifest)
    assert {item.path for item in documents} == {str(path) for path, _ in originals}
    assert db_path.read_bytes() == database_before
    monkeypatch.setattr(sqlite3, 'connect', lambda *args, **kwargs: pytest.fail('must use JSON after migration'))
    assert len(Catalog(db_path, archive.directory).documents) == 2
    assert all(path.read_bytes() == raw for path, raw in originals)


def test_new_schwab_archive_never_creates_a_database(tmp_path):
    legacy = tmp_path / 'state/catalog.sqlite3'
    archive = Catalog(legacy, tmp_path / 'downloads')
    original = tmp_path / 'one.pdf'
    original.write_bytes(pdf_bytes())
    archive.store(Candidate('account', 'Statement', '2026-03-04'), original)
    archive.checkpoint(complete=True)
    assert not legacy.exists()
    assert not list(tmp_path.rglob('*.sqlite*'))
    assert len(checked_download_manifest(archive.manifest)) == 1


def patch_personal_browser(monkeypatch, candidates):
    page = SimpleNamespace(context=object())
    monkeypatch.setattr(tax_downloader, 'chrome_page', lambda *a, **k: contextlib.nullcontext(page))
    monkeypatch.setattr(tax_downloader, '_is_logged_in', lambda *a: True)
    monkeypatch.setattr(tax_downloader, '_wait_for_login', lambda *a: None)
    monkeypatch.setattr(tax_downloader, '_open_documents', lambda *a: None)
    monkeypatch.setattr(tax_downloader, '_discover', lambda *a: candidates)


def test_personal_sync_stops_after_partial_download_and_can_resume(tmp_path, monkeypatch):
    config = tmp_path / 'config.yaml'
    config.write_text('{}')
    candidates = [tax_downloader.Candidate(f'https://example.test/{n}', f'Avis {n}', 2026) for n in range(2)]
    patch_personal_browser(monkeypatch, candidates)
    responses = iter([(pdf_bytes('one'), {}), RuntimeError('network failed')])
    def fetch(*args):
        value = next(responses)
        if isinstance(value, Exception):
            raise value
        return value
    monkeypatch.setattr(tax_downloader, '_fetch_pdf', fetch)
    monkeypatch.setattr(source_import, 'PaperlessClient', lambda *_: pytest.fail('must not import partial download'))
    assert tax_cli.main(['--config', str(config), 'sync']) == 1
    directory = tmp_path / 'downloads'
    assert not (directory / 'manifest.json').exists()
    assert len(json.loads((directory / 'manifest.incomplete.json').read_text())['documents']) == 1
    assert json.loads((directory / 'download-report.json').read_text())['state'] == 'incomplete'
    calls = []
    monkeypatch.setattr(tax_downloader, '_fetch_pdf', lambda context, candidate: calls.append(candidate.url) or (pdf_bytes('two'), {}))
    tax_downloader.download_all(ImpotsConfig(download_dir=directory))
    assert calls == [candidates[1].url]
    documents = checked_download_manifest(directory / 'manifest.json')
    assert len(documents) == 2
    assert all(Path(item.path).stat().st_mode & 0o777 == 0o600 for item in documents)


def test_personal_existing_pdf_is_verified_before_skip(tmp_path, monkeypatch):
    candidate = tax_downloader.Candidate('https://example.test/one', 'Avis', 2026)
    patch_personal_browser(monkeypatch, [candidate])
    monkeypatch.setattr(tax_downloader, '_fetch_pdf', lambda *a: (pdf_bytes(), {}))
    settings = ImpotsConfig(download_dir=tmp_path / 'downloads')
    original = tax_downloader.download_all(settings)[0]
    manifest = settings.download_dir / 'manifest.json'
    before = manifest.read_bytes()
    Path(original.path).write_bytes(pdf_bytes('changed'))
    with pytest.raises(RuntimeError, match='missing or changed'):
        tax_downloader.download_all(settings)
    assert manifest.read_bytes() == before


def test_empty_import_replaces_stale_report_without_connecting(tmp_path, monkeypatch):
    path = tmp_path / 'config.yaml'
    path.write_text('{}')
    archive = Catalog(tmp_path / 'catalog.sqlite3', tmp_path / 'downloads')
    archive.checkpoint(complete=True)
    config = common_config(path, source='schwab')
    config.report_path.write_text('stale')
    monkeypatch.setattr(source_import, 'PaperlessClient', lambda *_: pytest.fail('empty import needs no API'))
    assert source_import.import_archive(config, dry_run=True) == 0
    assert json.loads(config.report_path.read_text())['results'] == []
