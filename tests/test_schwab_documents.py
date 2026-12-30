from datetime import date

import pytest

from schwab_documents.downloader import parse_documents


def item(source_id="one", date="03/04/2026", name="Statement (Corrected)"):
    return {"documentId": source_id, "date": date, "documentName": name,
            "accountDisplayName": "Equity Awards - EXAMPLE", "type": "Statements",
            "downloadOptions": ["PDF"]}


def test_identical_visible_metadata_preserves_distinct_source_documents():
    rows = parse_documents({"documents": [item("one"), item("two")]})
    assert rows[0].candidate.key != rows[1].candidate.key
    assert rows[0].candidate.created == "2026-03-04"
    assert "(Corrected)" in rows[0].candidate.title


def test_tax_documents_appended_by_server_are_sorted_like_the_ui():
    documents = [item("recent", "05/01/2026"), item("older", "02/01/2026"),
                 item("tax", "03/04/2026"), item("same-day", "03/04/2026")]
    result = parse_documents({"documents": documents})
    assert [row.candidate.source_id for row in result] == ["recent", "tax", "same-day", "older"]


@pytest.mark.parametrize("payload", [{}, {"documents": None}, {"documents": [item(), item()]},
                                      {"documents": [item(date="02/30/2026")]}])
def test_malformed_or_ambiguous_source_data_is_rejected(payload):
    with pytest.raises((ValueError, KeyError)):
        parse_documents(payload)


def test_explicit_empty_source_result_is_valid():
    assert parse_documents({"documents": []}) == []
