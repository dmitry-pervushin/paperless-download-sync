import io
import json

import pikepdf
import pytest

from paperless_import_common.archive import DocumentArchive
from paperless_import_common.manifest import checked_download_manifest


def pdf_bytes(marker='one'):
    with pikepdf.new() as pdf:
        pdf.add_blank_page()
        pdf.docinfo['/Producer'] = marker
        output = io.BytesIO()
        pdf.save(output)
        return output.getvalue()


def test_archive_reuses_identical_pdfs_and_preserves_versions_across_interrupted_downloads(tmp_path):
    archive = DocumentArchive(tmp_path, 'example')
    original = pdf_bytes()
    first, saved = archive.store(original, source_key='one', title='Statement', source_url='https://example.test/doc', year=2026)
    assert saved
    archive.checkpoint(complete=True)
    good = archive.manifest.read_bytes()
    same, saved = archive.store(original, source_key='one', title='Statement', source_url='https://example.test/doc', year=2026)
    assert not saved and same.path == first.path
    corrected = pdf_bytes('corrected')
    second, saved = archive.store(corrected, source_key='one', title='Statement', source_url='https://example.test/doc', year=2026)
    assert saved and second.path != first.path
    assert archive.manifest.read_bytes() == good
    assert len(checked_download_manifest(archive.manifest)) == 1
    resumed = DocumentArchive(tmp_path, 'example')
    assert len(resumed.documents) == 2
    resumed.checkpoint(complete=True)
    assert len(checked_download_manifest(resumed.manifest)) == 2
    from pathlib import Path
    assert Path(first.path).read_bytes() == original
    assert Path(second.path).read_bytes() == corrected
    assert not resumed.incomplete.exists()
    assert resumed.manifest.stat().st_mode & 0o777 == 0o600


def test_archive_refuses_invalid_or_corrupted_pdfs_and_wrong_sources(tmp_path):
    archive = DocumentArchive(tmp_path, 'example')
    with pytest.raises(ValueError, match='not a PDF'):
        archive.store(b'not pdf', source_key='one', title='Statement', source_url='')
    item, _ = archive.store(pdf_bytes(), source_key='one', title='Statement', source_url='')
    archive.checkpoint(complete=True)
    from pathlib import Path
    Path(item.path).write_bytes(b'corrupt')
    with pytest.raises(RuntimeError, match='missing or changed'):
        checked_download_manifest(archive.manifest)
    with pytest.raises(ValueError, match='another source'):
        DocumentArchive(tmp_path, 'other')


def test_first_interrupted_download_cannot_be_imported(tmp_path):
    archive = DocumentArchive(tmp_path, 'example')
    archive.store(pdf_bytes(), source_key='one', title='Statement', source_url='')
    with pytest.raises(RuntimeError, match='No completed'):
        checked_download_manifest(archive.manifest)
    archive.manifest.write_text(json.dumps({'complete':False,'documents':[]}))
    with pytest.raises(RuntimeError, match='incomplete'):
        checked_download_manifest(archive.manifest)
