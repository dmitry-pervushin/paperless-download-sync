"""Source-independent comparison of normalized PDF documents."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Sequence

from .pdf_normalize import same_pdf_structure


EXACT_CONTENT = "exact normalized PDF content"


@dataclass(frozen=True)
class PdfDocument:
    path: Path
    title: str = ""
    filename: str = ""


@dataclass(frozen=True)
class PdfComparisonProfile:
    name: str
    recognizes: Callable[[PdfDocument], bool]
    prepare: Callable[[Any], bool]
    reason: str


def compare_pdf_content(
    first: PdfDocument,
    second: PdfDocument,
    *,
    profiles: Sequence[PdfComparisonProfile] | None = None,
) -> str | None:
    """Return the match reason, or None; never modify either saved PDF.

    Inputs are normalized copies. Exact graph comparison runs first. An
    optional document profile must recognize both documents before applying
    its comparison-only transformations in memory. An empty profile sequence
    explicitly selects strict comparison.
    """
    if same_pdf_structure(first.path, second.path):
        return EXACT_CONTENT
    if profiles is None:
        from .pdf_profiles import DEFAULT_PROFILES
        profiles = DEFAULT_PROFILES
    for profile in profiles:
        if (profile.recognizes(first) and profile.recognizes(second)
                and same_pdf_structure(first.path, second.path, prepare=profile.prepare)):
            return profile.reason
    return None
