import hashlib
from pathlib import Path

import pikepdf
import pytest

from paperless_import_common.pdf_normalize import (
    candidate_document_groups,
    normalize_document_text,
    normalize_pdf,
    normalized_pdf_copy,
    same_pdf_structure,
)


def _write_pdf_with_service_data(path: Path, marker: str) -> None:
    with pikepdf.new() as document:
        page = document.add_blank_page(page_size=(200, 300))
        document.docinfo["/CreationDate"] = f"D:20260{marker}01000000Z"
        document.docinfo["/Producer"] = f"producer-{marker}"
        page.obj["/PieceInfo"] = pikepdf.Dictionary(
            Private=pikepdf.Dictionary(LastModified=f"D:20260{marker}01000000Z")
        )
        document.save(path)


def test_normalization_removes_service_data_and_is_deterministic(tmp_path: Path):
    first = tmp_path / "first.pdf"
    second = tmp_path / "second.pdf"
    first_normalized = tmp_path / "first-normalized.pdf"
    second_normalized = tmp_path / "second-normalized.pdf"
    _write_pdf_with_service_data(first, "1")
    _write_pdf_with_service_data(second, "2")

    assert hashlib.sha256(first.read_bytes()).digest() != hashlib.sha256(
        second.read_bytes()
    ).digest()
    first_result = normalize_pdf(first, first_normalized)
    second_result = normalize_pdf(second, second_normalized)

    assert first_result.sha256 == second_result.sha256
    assert first_result.page_count == second_result.page_count == 1
    with pikepdf.open(first_normalized) as normalized:
        assert not normalized.docinfo
        assert "/Metadata" not in normalized.Root
        assert "/PieceInfo" not in normalized.pages[0].obj


def test_normalized_copy_is_cached_by_source_content(tmp_path: Path):
    source = tmp_path / "source.pdf"
    _write_pdf_with_service_data(source, "1")

    first = normalized_pdf_copy(source, tmp_path / "cache")
    second = normalized_pdf_copy(source, tmp_path / "cache")

    assert first.cache_hit is False
    assert second.cache_hit is True
    assert first.path == second.path
    assert first.sha256 == second.sha256


def test_candidate_groups_use_filename_or_normalized_text():
    documents = [
        {"id": 1, "original_file_name": "same.pdf", "content": "first"},
        {"id": 2, "original_file_name": "SAME.PDF", "content": "second"},
        {
            "id": 3,
            "original_file_name": "different-a.pdf",
            "content": "A sufficiently long text " * 4,
        },
        {
            "id": 4,
            "original_file_name": "different-b.pdf",
            "content": "  A sufficiently long\ntext  " * 4,
        },
    ]
    groups = candidate_document_groups(documents)
    assert [[item["id"] for item in group] for group in groups] == [[1, 2], [3, 4]]
    assert normalize_document_text(" A\u00a0B\nC ") == "a b c"


def write_subset_pdf(path, label="ABCDEF", program=b"font program", text="100", composite=False):
    with pikepdf.new() as pdf:
        page = pdf.add_blank_page()
        name = pikepdf.Name(f"/{label}+Example")
        descriptor = pikepdf.Dictionary(
            Type=pikepdf.Name.FontDescriptor, FontName=name,
            FontFile2=pdf.make_stream(program),
        )
        font = pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.TrueType,
            BaseFont=name, FontDescriptor=descriptor,
        )
        if composite:
            font.Subtype = pikepdf.Name.CIDFontType2
            font = pikepdf.Dictionary(
                Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type0,
                BaseFont=name, DescendantFonts=pikepdf.Array([font]),
                Encoding=pikepdf.Name("/Identity-H"),
            )
        page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=pdf.make_indirect(font)))
        page.Contents = pdf.make_stream(f"BT /F1 12 Tf ({text}) Tj ET".encode())
        pdf.save(path)


@pytest.mark.parametrize("composite", [False, True])
def test_subset_labels_are_based_on_program_and_keep_font_names_consistent(tmp_path, composite):
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    write_subset_pdf(first, "ABCDEF", composite=composite)
    write_subset_pdf(second, "ZYXWVU", composite=composite)
    one = normalized_pdf_copy(first, tmp_path / "cache")
    two = normalized_pdf_copy(second, tmp_path / "cache")
    assert one.path.parent.name == "v2"
    assert one.path.read_bytes() == two.path.read_bytes()
    with pikepdf.open(one.path) as pdf:
        font = pdf.pages[0].Resources.Font.F1
        descendant = font.DescendantFonts[0] if composite else font
        assert font.BaseFont == descendant.BaseFont == descendant.FontDescriptor.FontName


def test_different_font_programs_and_content_stay_different(tmp_path):
    paths = [tmp_path / f"{i}.pdf" for i in range(3)]
    write_subset_pdf(paths[0])
    write_subset_pdf(paths[1], program=b"different glyph program")
    write_subset_pdf(paths[2], text="200")
    copies = [normalized_pdf_copy(path, tmp_path / "cache") for path in paths]
    assert len({copy.sha256 for copy in copies}) == 3
    assert not same_pdf_structure(copies[0].path, copies[1].path)
    assert not same_pdf_structure(copies[0].path, copies[2].path)


def write_ordered_pdf(path, reverse=False, text="100", font="Courier", field="original", reverse_pages=False):
    with pikepdf.new() as pdf:
        first = pdf.add_blank_page()
        second = pdf.add_blank_page()
        names = ["Helvetica", font]
        fonts = {name: pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont=pikepdf.Name("/" + name),
        )) for name in (list(reversed(names)) if reverse else names)}
        first.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=fonts["Helvetica"], F2=fonts[font]))
        first.Contents = pdf.make_stream(f"BT /F1 12 Tf ({text}) Tj /F2 12 Tf (World) Tj ET".encode())
        second.Resources = first.Resources
        second.Contents = pdf.make_stream(b"BT /F1 12 Tf (Second page) Tj ET")
        widget = pdf.make_indirect(pikepdf.Dictionary(
            Type=pikepdf.Name.Annot, Subtype=pikepdf.Name.Widget, FT=pikepdf.Name.Tx,
            T="example", V=field, Rect=[0, 0, 100, 20], P=first.obj,
        ))
        first.Annots = pikepdf.Array([widget])
        pdf.Root.AcroForm = pikepdf.Dictionary(Fields=pikepdf.Array([widget]))
        if reverse_pages:
            pdf.Root.Pages.Kids = pikepdf.Array(list(reversed(pdf.Root.Pages.Kids)))
        pdf.save(path, object_stream_mode=pikepdf.ObjectStreamMode.generate)


def test_normalized_structure_ignores_object_numbering_but_preserves_forms_and_cycles(tmp_path):
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    write_ordered_pdf(first)
    write_ordered_pdf(second, reverse=True)
    one = normalized_pdf_copy(first, tmp_path / "cache")
    two = normalized_pdf_copy(second, tmp_path / "cache")
    assert one.sha256 != two.sha256  # Regression: byte-only comparison misses this pair.
    assert same_pdf_structure(one.path, two.path)


def test_toolbox_groups_equal_structure_and_equal_hashes_without_hiding_corrections(tmp_path):
    from paperless_import_common.paperless import find_normalized_duplicates
    paths = [tmp_path / f'{i}.pdf' for i in (1, 2, 3, 4)]
    write_ordered_pdf(paths[0])
    write_ordered_pdf(paths[1], reverse=True)
    write_ordered_pdf(paths[2], text='200')
    paths[3].write_bytes(paths[0].read_bytes())

    class Client:
        def iter_documents(self):
            return iter([{'id':i,'title':'Statement','original_file_name':'statement.pdf'} for i in (1, 2, 3, 4)])

        def download_original(self, document_id, destination):
            destination.write_bytes(paths[document_id - 1].read_bytes())

    report = find_normalized_duplicates(Client(), tmp_path/'normalized', tmp_path/'sources')
    assert report.failures == ()
    assert len(report.duplicate_groups) == 1
    group = report.duplicate_groups[0]
    assert group.document_ids == (1, 2, 4)
    assert group.sha256 is None
    assert group.comparison_reason == 'exact normalized PDF content'


@pytest.mark.parametrize("change", [{"text": "200"}, {"font": "Times-Bold"},
                                    {"field": "changed"}, {"reverse_pages": True}])
def test_structure_comparison_keeps_content_font_form_and_page_order_changes(tmp_path, change):
    first, second = tmp_path / "first.pdf", tmp_path / "second.pdf"
    write_ordered_pdf(first)
    write_ordered_pdf(second, **change)
    one = normalized_pdf_copy(first, tmp_path / "cache")
    two = normalized_pdf_copy(second, tmp_path / "cache")
    assert not same_pdf_structure(one.path, two.path)


def test_v2_cache_preserves_v1_entries(tmp_path):
    source = tmp_path / "source.pdf"
    write_subset_pdf(source)
    old = tmp_path / "cache" / "v1" / "old.pdf"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old cached bytes")
    normalized_pdf_copy(source, tmp_path / "cache")
    assert old.read_bytes() == b"old cached bytes"


@pytest.mark.parametrize("match_by", ["cleaned_title", "filename"])
@pytest.mark.parametrize("representation", ["subset_labels", "object_order"])
def test_import_matches_historical_remote_and_reuses_verified_cache(tmp_path, monkeypatch, match_by, representation):
    from paperless_import_common.config import ImportConfig, PaperlessConfig
    from paperless_import_common.manifest import DownloadedDocument
    from paperless_import_common.paperless import import_missing

    local, raw, remote = (tmp_path / name for name in (
        "statement-123456789a.pdf", "raw.pdf", "v1.pdf",
    ))
    if representation == "subset_labels":
        write_subset_pdf(local, "ABCDEF")
        write_subset_pdf(raw, "ZYXWVU")
        with monkeypatch.context() as context:
            context.setattr("paperless_import_common.pdf_normalize._normalize_subset_font_names", lambda pdf: None)
            normalize_pdf(raw, remote)
    else:
        write_ordered_pdf(local)
        write_ordered_pdf(remote, reverse=True)
    remote_bytes = remote.read_bytes()
    digest = hashlib.sha256(remote_bytes).hexdigest()

    class Client:
        lists = hashes = downloads = 0

        def resolve_named_ids(self, *args):
            return {}

        def resolve_document_type_ids(self, *args):
            return {}

        def iter_documents(self):
            self.lists += 1
            yield {"id": 42, "modified": "now",
                   "title": "Statement (dated)" if match_by == "cleaned_title" else "Other",
                   "original_file_name": "other.pdf" if match_by == "cleaned_title" else "statement-fedcba9876.pdf"}

        def hash_original(self, document_id):
            self.hashes += 1
            return digest

        def download_original(self, document_id, destination):
            self.downloads += 1
            assert document_id == 42
            destination.write_bytes(remote_bytes)

        def upload(self, *args, **kwargs):
            pytest.fail("Duplicate must never be uploaded")

    document = DownloadedDocument(str(local), hashlib.sha256(local.read_bytes()).hexdigest(),
                                  "", "Statement", 2026, "2026-01-01")
    config = PaperlessConfig(index_cache=tmp_path / "index.json")
    import_config = ImportConfig(normalized_dir=tmp_path / "normalized")
    client = Client()
    for _ in range(2):
        results = import_missing(client, [document], config, import_config, dry_run=True,
                                 title_cleaner=lambda value: value.split(" (")[0])
        assert results[0].action == "skipped"
        assert results[0].paperless_document_id == 42
    assert client.lists == 2  # One listing per run also supplies the candidate metadata.
    assert client.hashes == client.downloads == 1

    # Name equality alone cannot hide a corrected amount or changed font program.
    changes = ({"text": "200"}, {"program": b"different glyph program"}) if representation == "subset_labels" else ({"text": "200"}, {"field": "changed"})
    writer = write_subset_pdf if representation == "subset_labels" else write_ordered_pdf
    for kwargs in changes:
        writer(local, **kwargs)
        results = import_missing(client, [document], config, import_config, dry_run=True,
                                 title_cleaner=lambda value: value.split(" (")[0])
        assert results[0].action == "would_import"
    assert client.downloads == 1

    # A cached original must match the raw hash in the refreshed index.
    cached = tmp_path / "paperless-originals" / f"{digest}.pdf"
    cached.write_bytes(b"corrupt")
    import_missing(client, [document], config, import_config, dry_run=True,
                   title_cleaner=lambda value: value.split(" (")[0])
    assert client.downloads == 2
    assert cached.read_bytes() == remote_bytes


def test_import_does_not_upload_when_candidate_verification_fails(tmp_path):
    from paperless_import_common.config import ImportConfig, PaperlessConfig
    from paperless_import_common.manifest import DownloadedDocument
    from paperless_import_common.paperless import import_missing

    source = tmp_path / "source.pdf"
    write_subset_pdf(source)

    class Client:
        def resolve_named_ids(self, *args):
            return {}

        def resolve_document_type_ids(self, *args):
            return {}

        def iter_documents(self):
            return iter([{"id": 42, "modified": "now", "title": "Statement"}])

        def hash_original(self, document_id):
            return "a" * 64

        def download_original(self, document_id, destination):
            destination.write_bytes(b"changed since indexing")

        def upload(self, *args, **kwargs):
            pytest.fail("Unverified candidate must block upload")

    document = DownloadedDocument(str(source), "", "", "Statement", 2026, "2026-01-01")
    results = import_missing(Client(), [document],
                             PaperlessConfig(index_cache=tmp_path / "index.json"),
                             ImportConfig(normalized_dir=tmp_path / "normalized"))
    assert results[0].action == "error"
    assert "SHA-256 changed" in results[0].detail
