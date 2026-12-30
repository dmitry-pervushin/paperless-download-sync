"""Capture PDFs requested by an explicit browser action, including inline viewers."""
from __future__ import annotations

import time
from dataclasses import dataclass


@dataclass(frozen=True)
class CapturedPdf:
    content: bytes
    url: str


def capture_pdf(page, trigger, *, matches_request, timeout_seconds: int = 45) -> CapturedPdf:
    """Fetch only the exact authorized document request and preserve its UI response.

    Context routing also covers the first request of a new PDF popup. Reading
    through route.fetch avoids Chrome's inline PDF viewer consuming the body.
    The caller must identify its document request, not just its host or MIME.
    """
    context = page.context
    existing_pages = tuple(context.pages)
    captured, failures = [], []

    def route(handler):
        request = handler.request
        if not matches_request(request):
            handler.continue_()
            return
        try:
            response = handler.fetch(max_redirects=0, timeout=timeout_seconds * 1000)
            if response.status != 200 or "application/pdf" not in response.headers.get("content-type", "").lower():
                raise RuntimeError(f"Document action did not return a PDF (HTTP {response.status})")
            content = response.body()
            if not content[:1024].lstrip().startswith(b"%PDF-"):
                raise RuntimeError("Document action returned invalid PDF content")
            captured.append(CapturedPdf(content, request.url))
            handler.fulfill(response=response)
        except Exception as exc:
            failures.append(exc)
            handler.abort()

    context.route("**/*", route)
    try:
        trigger()
        deadline = time.monotonic() + timeout_seconds
        while not captured and not failures:
            if time.monotonic() >= deadline:
                raise TimeoutError("The document action did not produce its expected PDF")
            page.wait_for_timeout(100)
        if failures:
            raise failures[0]
        if len(captured) != 1:
            raise RuntimeError("One document action produced multiple PDF responses")
        return captured[0]
    finally:
        context.unroute("**/*", route)
        for popup in context.pages:
            if all(popup is not previous for previous in existing_pages) and popup.opener() == page:
                popup.close()
