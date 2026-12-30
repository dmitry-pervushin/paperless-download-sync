import json
from pathlib import Path

import httpx

from impots_paperless.config import ImportConfig, ImportRule, PaperlessConfig
from impots_paperless.manifest import DownloadedDocument
from impots_paperless.pdf_normalize import CachedNormalizedPdf
from impots_paperless.paperless import (
    IndexedDocument,
    PaperlessClient,
    _correspondent_id_for,
    _document_date_for,
    _document_type_id_for,
    _filename_tag_ids_for,
    _load_index,
    _write_index,
    documents_matching_original_filenames,
    find_exact_duplicates,
    find_original_filename_duplicates,
    max_archive_serial_numbers,
    import_missing,
)


def test_index_roundtrip(tmp_path: Path):
    path = tmp_path / "index.json"
    documents = {
        12: IndexedDocument(id=12, modified="2026-01-02T03:04:05Z", sha256="a" * 64)
    }
    _write_index(path, documents)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert _load_index(path) == documents


def test_find_exact_duplicates(tmp_path: Path):
    class FakeClient:
        def iter_documents(self):
            return iter(
                [
                    {"id": 3, "modified": "a"},
                    {"id": 7, "modified": "b"},
                    {"id": 9, "modified": "c"},
                ]
            )

        def hash_original(self, document_id: int) -> str:
            return "same" if document_id in (3, 9) else "unique"

    groups = find_exact_duplicates(FakeClient(), tmp_path / "index.json")
    assert len(groups) == 1
    assert groups[0].sha256 == "same"
    assert groups[0].document_ids == (3, 9)


def test_max_archive_serial_number_in_each_thousand():
    maxima = max_archive_serial_numbers(
        iter(
            [
                {"id": 1, "archive_serial_number": 42, "title": "First"},
                {"id": 2, "archive_serial_number": 999, "title": "Last"},
                {"id": 3, "archive_serial_number": 1000, "title": "Next"},
                {"id": 4, "archive_serial_number": 1201, "title": "Maximum"},
                {"id": 5, "archive_serial_number": None, "title": "No NRA"},
            ]
        )
    )
    assert [
        (
            item.range_start,
            item.range_end,
            item.archive_serial_number,
            item.document_id,
        )
        for item in maxima
    ] == [(0, 999, 999, 2), (1000, 1999, 1201, 4)]


def test_document_date_prefers_title_then_uses_rule_as_fallback():
    config = ImportConfig(
        rules=(ImportRule("Avis", date="01/05/$Y"),)
    )
    path = Path("2026 - Avis.pdf")

    assert _document_date_for(
        path, config, 2026, "Avis (le 14/05/2023, à 12:54)"
    ) == ("2023-05-14", "from title '(le 14/05/2023, à 12:54)'")
    filename_date, filename_reason = _document_date_for(
        Path("2025 - Avis_le_03_06_2025_a_10_00_.pdf"),
        config,
        2025,
        "Avis without an exact date",
    )
    assert filename_date == "2025-06-03"
    assert "derived from title" in filename_reason
    fallback_date, fallback_reason = _document_date_for(
        path, config, 2026, "Avis without an exact date"
    )
    assert fallback_date == "2026-05-01"
    assert "rule date '01/05/$Y'" in fallback_reason
    assert "$Y=2026" in fallback_reason


def test_find_duplicate_original_filenames_case_insensitively():
    groups = find_original_filename_duplicates(
        [
            {"id": 8, "original_file_name": "Tax Return.pdf"},
            {"id": 3, "original_file_name": "tax return.PDF"},
            {"id": 4, "original_file_name": "invoice.pdf"},
            {"id": 5, "original_file_name": ""},
            {"id": 6, "original_file_name": None},
        ]
    )
    assert len(groups) == 1
    assert groups[0].original_file_name == "Tax Return.pdf"
    assert groups[0].document_ids == (3, 8)


def test_downloaded_filenames_match_exactly_not_as_substrings():
    matches = documents_matching_original_filenames(
        [
            {"id": 1, "original_file_name": "Tax.pdf"},
            {"id": 2, "original_file_name": "tax.PDF"},
            {"id": 3, "original_file_name": "copy-Tax.pdf"},
        ],
        ["TAX.pdf"],
    )

    assert [document["id"] for document in matches] == [1, 2]


def test_delete_document_uses_paperless_document_endpoint(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    requests: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        return httpx.Response(204, request=request)

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/", transport=httpx.MockTransport(handler)
    )
    try:
        client.delete_document(42)
    finally:
        client.close()

    assert requests == [("DELETE", "/api/documents/42/")]


def test_pagination_uses_configured_https_origin(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    requested_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_urls.append(str(request.url))
        page = request.url.params.get("page")
        if page == "2":
            return httpx.Response(
                200,
                json={"results": [{"id": 2}], "next": None},
                request=request,
            )
        return httpx.Response(
            200,
            json={
                "results": [{"id": 1}],
                "next": (
                    "http://paperless.example/api/documents/"
                    "?ordering=id&page=2&page_size=100"
                ),
            },
            request=request,
        )

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert [item["id"] for item in client.iter_documents()] == [1, 2]
    finally:
        client.close()

    assert requested_urls == [
        "https://paperless.example/api/documents/?page_size=100&ordering=id",
        (
            "https://paperless.example/api/documents/"
            "?ordering=id&page=2&page_size=100"
        ),
    ]


def test_resolve_existing_tag_by_name(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"id": 4, "name": "Archive"},
                    {"id": 17, "name": "Incoming"},
                ],
                "next": None,
            },
            request=request,
        )

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    try:
        assert client.resolve_tag_ids(("incoming",)) == (17,)
    finally:
        client.close()


def test_resolve_import_metadata_by_name(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/correspondents/":
            results = [{"id": 8, "name": "Impots.gouv.fr"}]
        else:
            results = [
                {"id": 12, "name": "Avis d'impot"},
                {"id": 15, "name": "Declaration"},
            ]
        return httpx.Response(
            200, json={"results": results, "next": None}, request=request
        )

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/", transport=httpx.MockTransport(handler)
    )
    try:
        assert client.resolve_correspondent_id("impots.GOUV.fr") == 8
        assert client.resolve_document_type_ids(
            ("Avis d'impot", "Declaration")
        ) == {"Avis d'impot": 12, "Declaration": 15}
    finally:
        client.close()


def test_document_type_uses_first_case_insensitive_regex_match():
    config = ImportConfig(
        document_type_id=99,
        rules=(
            ImportRule(
                r"Avis_de_taxes_foncieres",
                document_type="Avis d'impot",
            ),
            ImportRule("Decla_en_ligne", document_type="Declaration"),
        ),
    )
    assert _document_type_id_for(
        Path("prefix 2026 - AVIS_DE_TAXES_FONCIERES copy.pdf"),
        config,
        {"Avis d'impot": 12, "Declaration": 15},
    ) == (12, (r"Avis_de_taxes_foncieres", "Avis d'impot"))
    assert _document_type_id_for(
        Path("other.pdf"), config, {"Avis d'impot": 12, "Declaration": 15}
    ) == (99, None)


def test_correspondent_uses_empty_regex_as_final_catch_all():
    config = ImportConfig(
        rules=(
            ImportRule("special", correspondent_name="Special office"),
            ImportRule("", correspondent_name="Direction des finances"),
        )
    )
    ids = {"Special office": 7, "Direction des finances": 44}

    assert _correspondent_id_for(Path("ordinary.pdf"), config, ids, 0) == (
        44,
        ("", "Direction des finances"),
    )


def test_all_matching_rules_add_tags_without_duplicates():
    config = ImportConfig(
        rules=(
            ImportRule("Decla_en_ligne", tags=("impots", "declaration")),
            ImportRule("2026", tags=("impots", "year-2026")),
            ImportRule("does-not-match", tags=("unused",)),
        )
    )
    tag_ids, patterns = _filename_tag_ids_for(
        Path("2026 - Decla_en_ligne.pdf"),
        config,
        {"impots": 1, "declaration": 2, "year-2026": 3, "unused": 4},
    )
    assert tag_ids == (1, 2, 3)
    assert patterns == ("Decla_en_ligne", "2026")


def test_title_pattern_is_an_additional_rule_condition():
    config = ImportConfig(
        rules=(
            ImportRule(
                "Avis_de_taxes_foncieres",
                tags=("Villa Clary",),
                title_pattern="RUE DESIREE CLARY",
            ),
            ImportRule(
                "Avis_de_taxes_foncieres",
                tags=("L'Oasis",),
                title_pattern="(?:AV|AVENUE) DE GRASSE",
            ),
        )
    )
    resolved = {"Villa Clary": 10, "L'Oasis": 11}

    assert _filename_tag_ids_for(
        Path("2026 - Avis_de_taxes_foncieres.pdf"),
        config,
        resolved,
        "Avis de taxes foncières 73 AV DE GRASSE, 06 CAGNES SUR MER",
    )[0] == (11,)


def test_empty_filename_pattern_can_classify_any_title():
    config = ImportConfig(
        rules=(
            ImportRule("", tags=("VL",), title_pattern="GARI?OUMI?OU"),
        )
    )

    assert _filename_tag_ids_for(
        Path("2025 - Avis_de_taxes_foncieres.pdf"),
        config,
        {"VL": 12},
        "Avis 240 CHE DE GAROUMIOU, 06 VILLENEUVE-LOUBET",
    )[0] == (12,)
    assert _filename_tag_ids_for(
        Path("future.pdf"),
        config,
        {"VL": 12},
        "Avis GARIOUMOU",
    )[0] == (12,)


def test_update_existing_document_metadata(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"id": 42}, request=request)

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/", transport=httpx.MockTransport(handler)
    )
    try:
        client.update_metadata(
            42,
            correspondent_id=8,
            document_type_id=12,
            created="2023-05-14",
        )
    finally:
        client.close()

    assert captured == {
        "method": "PATCH",
        "path": "/api/documents/42/",
        "json": {
            "correspondent": 8,
            "document_type": 12,
            "created": "2023-05-14",
        },
    }


def test_update_existing_document_adds_tags_without_removing_old_ones(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"id": 42, "tags": [5, 7]}, request=request)
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, json={"id": 42}, request=request)

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/", transport=httpx.MockTransport(handler)
    )
    try:
        client.update_metadata(42, add_tag_ids=(7, 9))
    finally:
        client.close()

    assert captured["json"] == {"tags": [5, 7, 9]}


def test_import_dry_run_does_not_upload(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    pdf = tmp_path / "2026 - Decla_en_ligne.pdf"
    pdf.write_bytes(b"%PDF example")
    normalized_pdf = tmp_path / "normalized.pdf"
    normalized_pdf.write_bytes(b"normalized")
    monkeypatch.setattr(
        "impots_paperless.paperless.normalized_pdf_copy",
        lambda source, cache_dir: CachedNormalizedPdf(
            normalized_pdf, "a" * 64, 1, False
        ),
    )

    class FakeClient:
        def resolve_named_ids(self, endpoint, kind, names):
            if endpoint == "tags":
                assert kind == "tag"
                return {"declaration": 23}
            assert endpoint == "correspondents"
            assert kind == "correspondent"
            return {"Impots.gouv.fr": 8}

        def resolve_document_type_ids(self, names):
            return {"Declaration": 15}

        def iter_documents(self):
            return iter([])

        def upload(self, *args, **kwargs):
            raise AssertionError("dry-run must not upload")

    document = DownloadedDocument(
        path=str(pdf),
        sha256="a" * 64,
        source_url="https://example.invalid",
        title="Declaration (le 14/05/2023, à 12:54)",
        year=2026,
        downloaded_at="2026-01-01T00:00:00+00:00",
    )
    paperless_config = PaperlessConfig(
        token_env="UNUSED", index_cache=tmp_path / "index.json"
    )
    import_config = ImportConfig(
        rules=(
            ImportRule(
                "Decla_en_ligne",
                document_type="Declaration",
                tags=("declaration",),
            ),
            ImportRule("", correspondent_name="Impots.gouv.fr"),
        ),
    )
    results = import_missing(
        FakeClient(),
        [document],
        paperless_config,
        import_config,
        dry_run=True,
    )
    assert results[0].action == "would_import"
    assert "correspondent='Impots.gouv.fr'" in results[0].detail
    assert "document_type='Declaration'" in results[0].detail
    assert "tags=('declaration',)" in results[0].detail
    assert "created=2023-05-14" in results[0].detail
    output = capsys.readouterr().out
    assert "\033[33m2026 - Decla_en_ligne.pdf\033[0m" in output
    assert "status: not found in Paperless" in output
    assert (
        "type: \033[94mDeclaration\033[0m — filename regex 'Decla_en_ligne'"
        in output
    )
    assert "date: \033[94m2023-05-14\033[0m — from title" in output
    assert (
        "- \033[94mdeclaration\033[0m — filename regex 'Decla_en_ligne'"
        in output
    )
    assert "correspondent: \033[94mImpots.gouv.fr\033[0m — " in output


def test_existing_document_status_is_gray(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("FORCE_COLOR", "1")
    pdf = tmp_path / "existing.pdf"
    pdf.write_bytes(b"%PDF existing")
    digest = "b" * 64
    normalized_pdf = tmp_path / "normalized.pdf"
    normalized_pdf.write_bytes(b"normalized")
    monkeypatch.setattr(
        "impots_paperless.paperless.normalized_pdf_copy",
        lambda source, cache_dir: CachedNormalizedPdf(
            normalized_pdf, digest, 1, True
        ),
    )

    class FakeClient:
        def resolve_named_ids(self, endpoint, kind, names):
            return {}

        def resolve_document_type_ids(self, names):
            return {}

        def iter_documents(self):
            return iter([{"id": 42, "modified": "now"}])

        def hash_original(self, document_id):
            assert document_id == 42
            return digest

    document = DownloadedDocument(
        path=str(pdf),
        sha256=digest,
        source_url="https://example.invalid",
        title="Existing",
        year=2026,
        downloaded_at="2026-01-01T00:00:00+00:00",
    )
    results = import_missing(
        FakeClient(),
        [document],
        PaperlessConfig(token_env="UNUSED", index_cache=tmp_path / "index.json"),
        ImportConfig(),
        dry_run=True,
    )

    assert results[0].action == "skipped"
    output = capsys.readouterr().out
    assert (
        "\033[90m  status: already exists in Paperless as document 42 "
        "(exact normalized PDF content)\033[0m"
    ) in output
    assert "\033[94munset\033[0m" not in output


def test_import_uploads_the_normalized_copy(tmp_path: Path, monkeypatch):
    original = tmp_path / "original-name.pdf"
    original.write_bytes(b"original")
    normalized_path = tmp_path / "normalized-cache.pdf"
    normalized_path.write_bytes(b"normalized")
    normalized_digest = "c" * 64
    monkeypatch.setattr(
        "impots_paperless.paperless.normalized_pdf_copy",
        lambda source, cache_dir: CachedNormalizedPdf(
            normalized_path, normalized_digest, 2, False
        ),
    )
    captured = {}

    class FakeClient:
        def resolve_named_ids(self, endpoint, kind, names):
            return {}

        def resolve_document_type_ids(self, names):
            return {}

        def iter_documents(self):
            return iter([])

        def upload(self, document, import_config, **kwargs):
            captured.update(kwargs)
            return "task-1"

    document = DownloadedDocument(
        path=str(original),
        sha256="d" * 64,
        source_url="https://example.invalid/original",
        title="Original",
        year=2026,
        downloaded_at="2026-01-01T00:00:00+00:00",
    )
    results = import_missing(
        FakeClient(),
        [document],
        PaperlessConfig(token_env="UNUSED", index_cache=tmp_path / "index.json"),
        ImportConfig(
            normalized_dir=tmp_path / "cache",
            wait_for_tasks=False,
            rules=(ImportRule("", date="01/05/$Y"),),
        ),
    )

    assert captured["source_path"] == normalized_path
    assert captured["created"] == "2026-05-01"
    assert results[0].sha256 == normalized_digest
    assert results[0].action == "uploaded"


def test_upload_uses_valid_multipart_with_repeated_tags(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setenv("TEST_PAPERLESS_TOKEN", "secret")
    pdf = tmp_path / "tax.pdf"
    pdf.write_bytes(b"%PDF-1.7\nexample")
    normalized_pdf = tmp_path / "cached-normalized.pdf"
    normalized_pdf.write_bytes(b"%PDF-1.7\nnormalized")
    request_body = b""
    content_type = ""

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_body, content_type
        request_body = request.read()
        content_type = request.headers["content-type"]
        return httpx.Response(200, json="task-123", request=request)

    config = PaperlessConfig(
        url="https://paperless.example",
        token_env="TEST_PAPERLESS_TOKEN",
        index_cache=tmp_path / "index.json",
    )
    client = PaperlessClient(config)
    client.client.close()
    client.client = httpx.Client(
        base_url=config.url + "/",
        transport=httpx.MockTransport(handler),
    )
    document = DownloadedDocument(
        path=str(pdf),
        sha256="a" * 64,
        source_url="https://example.invalid/tax.pdf",
        title=(
            "Visualiser Avis d'impôt 2026 (le 14/05/2023, à 12:54) "
            "(nouvelle fenêtre)"
        ),
        year=2026,
        downloaded_at="2026-07-29T00:00:00+00:00",
    )
    try:
        task_id = client.upload(
            document,
            ImportConfig(tag_ids=(2, 7), correspondent_id=8),
            document_type_id=12,
            source_path=normalized_pdf,
        )
    finally:
        client.close()

    assert task_id == "task-123"
    assert content_type.startswith("multipart/form-data; boundary=")
    assert request_body.count(b'name="tags"') == 2
    assert b"\r\n\r\n2\r\n" in request_body
    assert b"\r\n\r\n7\r\n" in request_body
    assert b'name="correspondent"' in request_body
    assert b"\r\n\r\n8\r\n" in request_body
    assert b'name="document_type"' in request_body
    assert b"\r\n\r\n12\r\n" in request_body
    assert b'name="created"' in request_body
    assert b"\r\n\r\n2023-05-14\r\n" in request_body
    assert b"Avis d'imp\xc3\xb4t 2026" in request_body
    assert b"Visualiser" not in request_body
    assert b"nouvelle fen\xc3\xaatre" not in request_body
    assert b"12:54" not in request_body
    assert b'filename="tax.pdf"' in request_body
    assert b"%PDF-1.7\nnormalized" in request_body
    assert b"%PDF-1.7\nexample" not in request_body
