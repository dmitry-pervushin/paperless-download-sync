import json
from pathlib import Path

import pytest

from paperless_import_common.archive import DocumentArchive
from paperless_import_common.download import download_run
from paperless_import_common.manifest import checked_download_manifest
from test_archive import pdf_bytes


def store(archive, label):
    return archive.store(pdf_bytes(label), source_key=label, title=label, source_url='')[0]


def test_failed_download_keeps_published_snapshot_and_resumes_new_versions(tmp_path):
    archive = DocumentArchive(tmp_path / 'pdf', 'example')
    original = store(archive, 'original')
    archive.checkpoint(complete=True)
    published = archive.manifest.read_bytes()
    raw = Path(original.path).read_bytes()
    report_path = tmp_path / 'download-report.json'
    with pytest.raises(RuntimeError, match='network'):
        with download_run(archive, report_path) as report:
            report['phase'] = 'download'
            store(archive, 'correction')
            raise RuntimeError('network failed')
    assert archive.manifest.read_bytes() == published
    assert len(checked_download_manifest(archive.manifest)) == 1
    assert json.loads(report_path.read_text())['state'] == 'incomplete'
    resumed = DocumentArchive(archive.directory, 'example')
    assert len(resumed.documents) == 2
    with download_run(resumed, report_path):
        pass
    assert len(checked_download_manifest(resumed.manifest)) == 2
    assert not resumed.incomplete.exists()
    assert Path(original.path).read_bytes() == raw
    assert json.loads(report_path.read_text())['state'] == 'complete'


@pytest.mark.parametrize('missing', [False, True])
def test_damaged_history_cannot_disappear_into_a_complete_snapshot(tmp_path, missing):
    archive = DocumentArchive(tmp_path / 'pdf', 'example')
    old = store(archive, 'old')
    archive.checkpoint(complete=True)
    published = archive.manifest.read_bytes()
    path = Path(old.path)
    path.unlink() if missing else path.write_bytes(b'corrupt')
    resumed = DocumentArchive(archive.directory, 'example')
    assert old.sha256 in resumed.documents
    with pytest.raises(RuntimeError, match='missing or changed'):
        with download_run(resumed, tmp_path / 'report.json'):
            store(resumed, 'new')
    assert resumed.manifest.read_bytes() == published
    assert len(json.loads(resumed.incomplete.read_text())['documents']) == 2
    assert json.loads((tmp_path / 'report.json').read_text())['state'] == 'incomplete'


def test_scan_does_not_publish_or_change_download_snapshots(tmp_path):
    archive = DocumentArchive(tmp_path / 'pdf', 'example')
    store(archive, 'old')
    archive.checkpoint(complete=True)
    published = archive.manifest.read_bytes()
    with download_run(archive, tmp_path / 'scan-report.json', scan=True) as report:
        report['seen'] = 7
    assert archive.manifest.read_bytes() == published
    assert not archive.incomplete.exists()


def test_first_failure_has_only_an_incomplete_archive(tmp_path):
    archive = DocumentArchive(tmp_path / 'pdf', 'example')
    with pytest.raises(KeyboardInterrupt):
        with download_run(archive, tmp_path / 'report.json'):
            store(archive, 'one')
            raise KeyboardInterrupt
    assert not archive.manifest.exists()
    assert archive.incomplete.exists()
    with pytest.raises(RuntimeError, match='No completed'):
        checked_download_manifest(archive.manifest)
    assert json.loads((tmp_path / 'report.json').read_text())['state'] == 'incomplete'


def test_failed_atomic_index_write_preserves_previous_index(tmp_path, monkeypatch):
    from paperless_import_common import state
    from paperless_import_common.paperless import IndexedDocument, _load_index, _write_index
    path = tmp_path / 'index.json'
    old = IndexedDocument(1, 'old', 'a' * 64)
    _write_index(path, {1: old})
    before = path.read_bytes()
    def interrupted(*args):
        raise OSError('disk write interrupted')
    monkeypatch.setattr(state.os, 'fsync', interrupted)
    with pytest.raises(OSError, match='interrupted'):
        _write_index(path, {2: IndexedDocument(2, 'new', 'b' * 64)})
    assert path.read_bytes() == before
    assert _load_index(path) == {1: old}
    assert list(tmp_path.iterdir()) == [path]


def test_shared_report_write_is_atomic_and_private(tmp_path, monkeypatch):
    from paperless_import_common import state
    from paperless_import_common.paperless import ImportResult, write_sync_report
    path = tmp_path / 'reports/import.json'
    write_sync_report(path, [ImportResult('one.pdf', 'a' * 64, 'skipped')])
    before = path.read_bytes()
    assert path.stat().st_mode & 0o777 == 0o600
    def interrupted(*args):
        raise OSError('disk write interrupted')
    monkeypatch.setattr(state.os, 'fsync', interrupted)
    with pytest.raises(OSError, match='interrupted'):
        write_sync_report(path, [])
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]
