import hashlib
from pathlib import Path

import pikepdf
import pytest

from paperless_import_common.pdf_compare import PdfDocument, PdfComparisonProfile, compare_pdf_content
from paperless_import_common.pdf_normalize import normalized_pdf_copy, same_pdf_structure


TITLE = "Avis de situation déclarative à l'impôt 2026 sur les revenus 2025"


def write_asdir(path, *, stamp="07/09/2026", barcode="OLD", amount="100", filed="14/05/2026",
                other_page="unchanged", marker=True, label="Date de téléchargement", split=False,
                font="CodeDatamatrix", changed_image=False, barcode_array=False):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(
            F1=pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name.Helvetica)),
            BC=pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font,
                Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name('/' + font))),
        ))
        image = pdf.make_stream(b'\xff\x00\x00' if changed_image else b'\x00\x00\x00')
        image.Type = pikepdf.Name.XObject
        image.Subtype = pikepdf.Name.Image
        image.Width = image.Height = 1
        image.ColorSpace = pikepdf.Name.DeviceRGB
        image.BitsPerComponent = 8
        page.Resources.XObject = pikepdf.Dictionary(Im1=image)
        body = (f"BT /F1 12 Tf (ASDIR) Tj ({filed}) Tj ({'2D-DOC' if marker else 'Other'}) Tj "
                f"q /BC 12 Tf " + (f"[({barcode}) 0] TJ " if barcode_array else f"({barcode}) Tj ") +
                f"Q (Income {amount}) Tj ({label} : {stamp}) Tj ET /Im1 Do").encode('latin1')
        if split:
            # Text/graphics state may continue across content streams.
            at = body.index(b'q /BC')
            page.Contents = pikepdf.Array([pdf.make_stream(body[:at]), pdf.make_stream(body[at:])])
        else:
            page.Contents = pdf.make_stream(body)
        second = pdf.add_blank_page()
        second.Resources = page.Resources
        second.Contents = pdf.make_stream(f"BT /F1 12 Tf ({other_page}) Tj ET".encode())
        pdf.save(path)


def matched(first, second, *, local_title=TITLE, remote_title=TITLE):
    return compare_pdf_content(PdfDocument(first, local_title), PdfDocument(second, remote_title))


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("barcode_array", [False, True])
def test_asdir_comparison_ignores_only_approved_stamp_data_and_never_writes_files(tmp_path, split, barcode_array):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first, split=split, barcode_array=barcode_array)
    write_asdir(second, stamp="30/12/2026", barcode="NEW", split=split, barcode_array=barcode_array)
    one = normalized_pdf_copy(first, tmp_path / 'normalized').path
    two = normalized_pdf_copy(second, tmp_path / 'normalized').path
    assert not same_pdf_structure(one, two)
    paths = (first, second, one, two)
    before = [hashlib.sha256(path.read_bytes()).digest() for path in paths]
    assert "ASDIR" in matched(one, two)
    assert before == [hashlib.sha256(path.read_bytes()).digest() for path in paths]


@pytest.mark.parametrize("change", [
    {"amount": "200"}, {"filed": "15/05/2026"}, {"other_page": "changed"},
    {"changed_image": True}, {"font": "OtherBarcode"},
])
def test_asdir_comparison_preserves_all_other_data(tmp_path, change):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first)
    write_asdir(second, stamp="30/12/2026", barcode="NEW", **change)
    assert matched(first, second) is None


@pytest.mark.parametrize("local_title,remote_title", [("Account Statement", TITLE), (TITLE, "Tax receipt")])
def test_asdir_policy_requires_both_documents_to_be_asdir(tmp_path, local_title, remote_title):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first)
    write_asdir(second, stamp="30/12/2026", barcode="NEW")
    assert matched(first, second, local_title=local_title, remote_title=remote_title) is None


@pytest.mark.parametrize("change", [{"label": "Date d'édition"}, {"stamp": "35/13/2026"}, {"marker": False}])
def test_asdir_policy_does_not_guess_at_unrecognized_dates_or_barcodes(tmp_path, change):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first, **({"marker": False} if "marker" in change else {}))
    write_asdir(second, barcode="NEW", **change)
    assert matched(first, second) is None


def test_ordinary_comparison_still_preserves_asdir_download_stamps(tmp_path):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first)
    write_asdir(second, stamp="30/12/2026", barcode="NEW")
    assert not same_pdf_structure(first, second)


def test_shared_import_uses_asdir_policy_and_supports_strict_comparison_without_hiding_corrections(tmp_path):
    from paperless_import_common.paperless import import_missing
    from paperless_import_common.config import ImportConfig, PaperlessConfig
    from paperless_import_common.manifest import DownloadedDocument

    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first)
    write_asdir(second, stamp="30/12/2026", barcode="NEW")
    original = first.read_bytes()

    class Client:
        def resolve_named_ids(self, *args):
            return {}

        def resolve_document_type_ids(self, *args):
            return {}

        def iter_documents(self):
            return iter([{"id": 42, "title": TITLE, "modified": "unchanged"}])

        def hash_original(self, document_id):
            return hashlib.sha256(original).hexdigest()

        def download_original(self, document_id, destination):
            destination.write_bytes(original)

        def upload(self, *args, **kwargs):
            pytest.fail("comparison checks must not upload")

    config = PaperlessConfig(index_cache=tmp_path / 'index.json')
    rules = ImportConfig(normalized_dir=tmp_path / 'normalized')

    def document():
        return DownloadedDocument(str(second), hashlib.sha256(second.read_bytes()).hexdigest(),
                                  "", TITLE, 2026, "2026-01-01")

    result = import_missing(Client(), [document()], config, rules, dry_run=True)[0]
    assert result.action == 'skipped'
    assert result.paperless_document_id == 42
    assert 'ASDIR' in result.detail
    assert import_missing(Client(), [document()], config, rules, dry_run=True,
                          comparison_profiles=())[0].action == 'would_import'
    write_asdir(second, stamp="30/12/2026", barcode="NEW", amount="200")
    assert import_missing(Client(), [document()], config, rules, dry_run=True)[0].action == 'would_import'


def test_asdir_recognition_uses_original_filenames_without_importer_metadata(tmp_path):
    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first)
    write_asdir(second, stamp="30/12/2026", barcode="NEW")
    name = '2026 - Avis_de_situation_declarative_a_l_impot_2026.pdf'
    assert 'ASDIR' in compare_pdf_content(PdfDocument(first, filename=name), PdfDocument(second, filename=name))


def test_comparison_supports_other_document_profiles_with_the_same_generic_text_mask(tmp_path):
    from paperless_import_common.pdf_text import mask_page_text

    first, second = tmp_path / 'old.pdf', tmp_path / 'new.pdf'
    write_asdir(first, label='Generated', marker=False)
    write_asdir(second, label='Generated', marker=False, stamp='30/12/2026')
    profile = PdfComparisonProfile(
        name='example', recognizes=lambda document: document.title == 'Example document',
        prepare=lambda pdf: mask_page_text(pdf, replace_text=lambda data:
            b'Generated : stable' if data.startswith(b'Generated : ') else None),
        reason='Example document: generation date ignored',
    )
    one, two = PdfDocument(first, 'Example document'), PdfDocument(second, 'Example document')
    assert compare_pdf_content(one, two) is None
    assert compare_pdf_content(one, two, profiles=(profile,)) == profile.reason
    assert compare_pdf_content(one, PdfDocument(second, 'Other document'), profiles=(profile,)) is None


@pytest.mark.parametrize('strict', [False, True])
def test_toolbox_uses_shared_comparison_and_keeps_corrected_documents_separate(tmp_path, strict):
    from paperless_import_common.paperless import find_normalized_duplicates

    paths = [tmp_path / f'{i}.pdf' for i in (1, 2, 3)]
    write_asdir(paths[0])
    write_asdir(paths[1], stamp='30/12/2026', barcode='NEW')
    write_asdir(paths[2], stamp='30/12/2026', barcode='NEW', amount='200')

    class Client:
        def iter_documents(self):
            return iter([{'id':i,'title':TITLE,'original_file_name':'asdir.pdf'} for i in (1, 2, 3)])

        def download_original(self, document_id, destination):
            destination.write_bytes(paths[document_id - 1].read_bytes())

    report = find_normalized_duplicates(Client(), tmp_path/'normalized', tmp_path/'sources',
                                         comparison_profiles=() if strict else None)
    assert report.failures == ()
    assert report.candidate_documents == 3
    if strict:
        assert report.duplicate_groups == ()
    else:
        assert len(report.duplicate_groups) == 1
        group = report.duplicate_groups[0]
        assert group.document_ids == (1, 2)
        assert group.sha256 is None  # The match is content-based, not a shared byte hash.
        assert 'ASDIR' in group.comparison_reason
