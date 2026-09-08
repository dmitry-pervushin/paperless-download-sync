from __future__ import annotations

import hashlib
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class NormalizedPdf:
    sha256: str
    page_count: int


@dataclass(frozen=True)
class CachedNormalizedPdf:
    path: Path
    sha256: str
    page_count: int
    cache_hit: bool


NORMALIZATION_CACHE_VERSION = "v1"


def normalize_document_text(value: object) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    return " ".join(text.split()).casefold()


def candidate_document_groups(
    documents: Iterable[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    documents_by_id: dict[int, dict[str, Any]] = {}
    parent: dict[int, int] = {}
    first_by_name: dict[str, int] = {}
    first_by_text: dict[str, int] = {}

    def find(document_id: int) -> int:
        parent.setdefault(document_id, document_id)
        while parent[document_id] != document_id:
            parent[document_id] = parent[parent[document_id]]
            document_id = parent[document_id]
        return document_id

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    for document in documents:
        document_id = int(document["id"])
        documents_by_id[document_id] = document
        parent[document_id] = document_id

        name = str(document.get("original_file_name") or "").strip().casefold()
        if name:
            if name in first_by_name:
                union(document_id, first_by_name[name])
            else:
                first_by_name[name] = document_id

        text = normalize_document_text(document.get("content"))
        # Very short OCR fragments are too generic to be useful candidates.
        if len(text) >= 50:
            if text in first_by_text:
                union(document_id, first_by_text[text])
            else:
                first_by_text[text] = document_id

    groups: dict[int, list[dict[str, Any]]] = {}
    for document_id, document in documents_by_id.items():
        groups.setdefault(find(document_id), []).append(document)
    return [
        sorted(group, key=lambda item: int(item["id"]))
        for group in groups.values()
        if len(group) > 1
    ]


def normalize_pdf(source: Path, destination: Path) -> NormalizedPdf:
    import pikepdf
    from pikepdf import sanitize

    catalog_keys = (
        "/Metadata",
        "/PieceInfo",
        "/Names",
        "/Outlines",
        "/PageLabels",
        "/OpenAction",
        "/AA",
        "/SpiderInfo",
        "/Collection",
        "/ViewerPreferences",
        "/PageMode",
        "/PageLayout",
        "/Lang",
        "/MarkInfo",
        "/StructTreeRoot",
    )
    page_keys = (
        "/Metadata",
        "/PieceInfo",
        "/LastModified",
        "/Thumb",
        "/AA",
        "/Dur",
        "/Trans",
        "/Tabs",
        "/StructParents",
    )
    annotation_keys = ("/A", "/AA", "/M", "/NM", "/P", "/StructParent")

    def discard_keys(dictionary: Any, keys: tuple[str, ...]) -> None:
        for key in keys:
            if key in dictionary:
                del dictionary[key]

    destination.parent.mkdir(parents=True, exist_ok=True)
    with pikepdf.open(source) as document:
        page_count = len(document.pages)
        sanitize.remove_attachments(document)
        sanitize.remove_collection(document)
        sanitize.remove_external_access(document)
        sanitize.remove_javascript(document)
        sanitize.remove_multimedia(document)
        sanitize.remove_private_app_data(document)
        sanitize.remove_search_index(document)
        sanitize.remove_thumbnails(document)
        sanitize.remove_web_capture(document)
        discard_keys(document.Root, catalog_keys)
        if "/ID" in document.trailer:
            del document.trailer["/ID"]
        try:
            del document.docinfo
        except AttributeError:
            pass

        for page in document.pages:
            discard_keys(page.obj, page_keys)
            for annotation in page.obj.get("/Annots", []):
                discard_keys(annotation, annotation_keys)

        # Remove metadata/private application records attached below the catalog
        # (for example XMP streams on images or form objects).
        for obj in document.objects:
            try:
                discard_keys(obj, ("/Metadata", "/PieceInfo", "/LastModified"))
                if obj.get("/Type") == pikepdf.Name("/Sig"):
                    discard_keys(
                        obj,
                        (
                            "/ByteRange",
                            "/Contents",
                            "/Cert",
                            "/Reference",
                            "/Changes",
                            "/M",
                            "/Name",
                            "/Location",
                            "/Reason",
                            "/ContactInfo",
                        ),
                    )
            except (AttributeError, TypeError):
                continue

        document.remove_unreferenced_resources()
        document.save(
            destination,
            static_id=True,
            preserve_pdfa=False,
            force_version="1.7",
            fix_metadata_version=False,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            normalize_content=True,
            linearize=False,
            recompress_flate=True,
        )

    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    return NormalizedPdf(digest, page_count)


def normalized_pdf_copy(source: Path, cache_dir: Path) -> CachedNormalizedPdf:
    """Return a deterministic cached copy keyed by the source PDF bytes."""
    import pikepdf

    source_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    version_dir = cache_dir / NORMALIZATION_CACHE_VERSION
    destination = version_dir / f"{source_digest}.pdf"
    if destination.exists():
        with pikepdf.open(destination) as document:
            page_count = len(document.pages)
        return CachedNormalizedPdf(
            path=destination,
            sha256=hashlib.sha256(destination.read_bytes()).hexdigest(),
            page_count=page_count,
            cache_hit=True,
        )

    version_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=f".{source_digest}-",
        suffix=".pdf",
        dir=version_dir,
        delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
    try:
        result = normalize_pdf(source, temporary_path)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)
    return CachedNormalizedPdf(
        path=destination,
        sha256=result.sha256,
        page_count=result.page_count,
        cache_hit=False,
    )
