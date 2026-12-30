import io
import json

import pikepdf
import pytest

from paperless_import_common.archive import DocumentArchive
from paperless_import_common.manifest import checked_download_manifest


def pdf_bytes(marker='one'):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Contents = pdf.make_stream(f'BT ({marker}) Tj ET'.encode())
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


def regenerated_pdf(*, stamp='20260101000000', amount='100'):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Contents = pdf.make_stream(f'BT (Income {amount}) Tj ET'.encode())
        pdf.docinfo['/CreationDate'] = f'D:{stamp}'
        pdf.docinfo['/ModDate'] = f'D:{stamp}'
        output = io.BytesIO()
        pdf.save(output)
        return output.getvalue()


@pytest.mark.parametrize('source', ['impots_pro', 'impots_particuliers', 'schwab'])
def test_regenerated_metadata_reuses_original_after_archive_restart(tmp_path, source):
    from pathlib import Path
    original = regenerated_pdf()
    regenerated = regenerated_pdf(stamp='20261231000000')
    assert original != regenerated
    archive = DocumentArchive(tmp_path, source)
    first, saved = archive.store(original, source_key='one', title='Statement', source_url='')
    assert saved
    archive.checkpoint(complete=True)
    published = archive.manifest.read_bytes()
    before = Path(first.path).read_bytes()
    resumed = DocumentArchive(tmp_path, source)
    same, saved = resumed.store(regenerated, source_key='one', title='Statement', source_url='')
    assert not saved
    assert same == first
    assert Path(first.path).read_bytes() == before == original
    assert len(list(tmp_path.rglob('*.pdf'))) == 1
    assert resumed.sources['one']['sha256'] == first.sha256
    assert resumed.sources['one']['path'] == first.path
    assert resumed.manifest.read_bytes() == published
    resumed.checkpoint(complete=True)
    assert checked_download_manifest(resumed.manifest) == [first]


def test_content_corrections_are_preserved_and_older_versions_can_be_reused(tmp_path):
    from pathlib import Path
    archive = DocumentArchive(tmp_path, 'example')
    original = regenerated_pdf(amount='100')
    first, _ = archive.store(original, source_key='one', title='Statement', source_url='')
    corrected = regenerated_pdf(amount='200')
    second, saved = archive.store(corrected, source_key='one', title='Statement', source_url='')
    assert saved and second.path != first.path
    # A regenerated older version must match retained history, not just the latest source entry.
    older = regenerated_pdf(stamp='20261231000000', amount='100')
    same, saved = archive.store(older, source_key='one', title='Statement', source_url='')
    assert not saved and same == first
    assert len(archive.documents) == 2
    assert len(list(tmp_path.rglob('*.pdf'))) == 2
    assert Path(first.path).read_bytes() == original
    assert Path(second.path).read_bytes() == corrected


def test_normalized_match_never_trusts_a_changed_original_even_with_cached_hash(tmp_path):
    from pathlib import Path
    archive = DocumentArchive(tmp_path, 'example')
    first, _ = archive.store(regenerated_pdf(), source_key='one', title='Statement', source_url='')
    archive.checkpoint(complete=True)
    published = archive.manifest.read_bytes()
    damaged = regenerated_pdf(amount='999')
    Path(first.path).write_bytes(damaged)
    with pytest.raises(RuntimeError, match='missing or changed'):
        archive.store(regenerated_pdf(stamp='20261231000000'), source_key='one', title='Statement', source_url='')
    assert Path(first.path).read_bytes() == damaged
    assert archive.manifest.read_bytes() == published
    assert len(list(tmp_path.rglob('*.pdf'))) == 1


def test_exact_raw_match_does_not_need_normalization(tmp_path, monkeypatch):
    archive = DocumentArchive(tmp_path, 'example')
    original = regenerated_pdf()
    first, _ = archive.store(original, source_key='one', title='Statement', source_url='')
    def forbidden(*args):
        pytest.fail('exact raw match must use the existing fast path')
    monkeypatch.setattr(archive, '_normalized_match', forbidden)
    same, saved = archive.store(original, source_key='one', title='Statement', source_url='')
    assert same == first and not saved
