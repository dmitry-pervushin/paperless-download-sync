"""Recognized ASDIR documents may vary only in download date and 2D-DOC."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime

from ..pdf_compare import PdfComparisonProfile, PdfDocument
from ..pdf_text import mask_page_text


_DATE = re.compile(rb"^(Date de t\xe9l\xe9chargement\s*:\s*)(\d{2}/\d{2}/\d{4})(\s*)$")
_BARCODE_FONT = re.compile(r"^/(?:[A-Z]{6}\+)?CodeDatamatrix$")


def recognizes_asdir(document: PdfDocument) -> bool:
    value = unicodedata.normalize("NFKD", document.title + " " + (document.filename or document.path.name))
    value = "".join(char for char in value if not unicodedata.combining(char))
    value = re.sub(r"[_-]+", " ", value)
    return bool(re.search(r"\bavis\s+de\s+situation\s+declarative\b", value, re.I))


def _replace_download_date(data: bytes) -> bytes | None:
    match = _DATE.fullmatch(data)
    if match:
        try:
            datetime.strptime(match[2].decode("ascii"), "%d/%m/%Y")
        except ValueError:
            return None
        return match[1] + b"01/01/2000" + match[3]
    return None


def prepare_asdir(pdf) -> bool:
    return mask_page_text(pdf, replace_text=_replace_download_date,
                          ignored_font_pattern=_BARCODE_FONT, font_marker=b"2D-DOC")


ASDIR_PROFILE = PdfComparisonProfile(
    name="asdir", recognizes=recognizes_asdir, prepare=prepare_asdir,
    reason="ASDIR: download date and 2D-DOC ignored; all other content identical",
)
