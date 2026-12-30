from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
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


NORMALIZATION_CACHE_VERSION = "v2"


def _pdf_structure(path: Path, prepare=None) -> tuple | None:
    """Represent the reachable PDF graph independently of object numbers.

    Keep array order, object sharing, names, strings, numeric values and exact
    stream contents. Encoding keys are omitted only when decoding succeeds.
    This compares existing normalized copies without rewriting either PDF.
    """
    import pikepdf

    seen = {}
    nodes = []

    def visit(obj):
        if isinstance(obj, pikepdf.Object) and obj.is_indirect:
            if obj.objgen in seen:
                return ("ref", seen[obj.objgen])
            index = len(nodes)
            seen[obj.objgen] = index
            nodes.append(None)
            nodes[index] = value(obj)
            return ("ref", index)
        return value(obj)

    def entries(obj, omit=()):
        return tuple((key, visit(obj[key])) for key in sorted(obj.keys()) if key not in omit)

    def value(obj):
        if isinstance(obj, pikepdf.Stream):
            try:
                data = obj.read_bytes()
                omit = ("/Length", "/Filter", "/DecodeParms")
                encoding = "decoded"
            except pikepdf.PdfError:
                # Unsupported codecs (e.g. DCT/JBIG2) remain exact encoded
                # streams with their filters and parameters still compared.
                data = obj.read_raw_bytes()
                omit = ("/Length",)
                encoding = "encoded"
            return ("stream", encoding, entries(obj, omit), data)
        if isinstance(obj, pikepdf.Dictionary):
            return ("dict", entries(obj))
        if isinstance(obj, pikepdf.Array):
            return ("array", tuple(visit(item) for item in obj))
        if isinstance(obj, pikepdf.Name):
            return ("name", str(obj))
        if isinstance(obj, pikepdf.String):
            return ("string", bytes(obj))
        if obj is None or isinstance(obj, bool):
            return obj
        if isinstance(obj, (int, float, Decimal)):
            return ("number", Decimal(str(obj)).normalize())
        raise TypeError(f"Unsupported PDF object type: {type(obj).__name__}")

    with pikepdf.open(path) as document:
        if prepare is not None and not prepare(document):
            return None
        root = visit(document.Root)
    return root, tuple(nodes)


def same_pdf_structure(first: Path, second: Path, *, prepare=None) -> bool:
    """Require equal normalized graphs and exact stream bytes, not visual similarity."""
    one = _pdf_structure(first, prepare)
    return one is not None and one == _pdf_structure(second, prepare)


def _normalize_subset_font_names(document: Any) -> None:
    """Replace producer-generated subset labels using embedded program bytes.

    Keep the family name and the actual program untouched. Unembedded fonts are
    deliberately excluded: their subset identity cannot be verified locally.
    """
    import pikepdf

    subset_name = re.compile(r"^/[A-Z]{6}\+(.+)$")

    def descriptor_program(descriptor: Any) -> bytes | None:
        parts = []
        for key in ("/FontFile", "/FontFile2", "/FontFile3"):
            stream = descriptor.get(key)
            if stream is not None:
                parts.append(key.encode() + b"\0" + stream.read_bytes())
        return b"\0".join(parts) if parts else None

    def rename(dictionary: Any, key: str, program: bytes) -> None:
        match = subset_name.fullmatch(str(dictionary.get(key, "")))
        if match:
            digest = hashlib.sha256(program).digest()
            prefix = "".join(chr(65 + byte % 26) for byte in digest[:6])
            dictionary[key] = pikepdf.Name(f"/{prefix}+{match[1]}")

    visited = set()

    def visit(obj: Any) -> None:
        if not isinstance(obj, (pikepdf.Dictionary, pikepdf.Stream, pikepdf.Array)):
            return
        if obj.is_indirect:
            if obj.objgen in visited:
                return
            visited.add(obj.objgen)
        if isinstance(obj, pikepdf.Array):
            for value in obj:
                visit(value)
            return
        if obj.get("/Type") == pikepdf.Name("/Font"):
            descriptors = []
            if obj.get("/FontDescriptor") is not None:
                descriptors.append(obj["/FontDescriptor"])
            for descendant in obj.get("/DescendantFonts", []):
                if descendant.get("/FontDescriptor") is not None:
                    descriptors.append(descendant["/FontDescriptor"])
            programs = []
            for descriptor in descriptors:
                program = descriptor_program(descriptor)
                if program is not None:
                    programs.append(program)
                    rename(descriptor, "/FontName", program)
            if programs:
                rename(obj, "/BaseFont", b"\0".join(programs))
        for value in obj.values():
            visit(value)

    visit(document.Root)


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
        _normalize_subset_font_names(document)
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
    """Return a deterministic cached copy keyed by source bytes and algorithm version."""
    import pikepdf
    from paperless_import_common.cache import cached_copy

    def build(destination: Path) -> None:
        normalize_pdf(source, destination)

    def validate(path: Path) -> None:
        with pikepdf.open(path):
            pass

    cached = cached_copy(source, cache_dir, NORMALIZATION_CACHE_VERSION, ".pdf", build, validate)
    with pikepdf.open(cached.path) as document:
        page_count = len(document.pages)
    return CachedNormalizedPdf(cached.path, cached.sha256, page_count, cached.cache_hit)
