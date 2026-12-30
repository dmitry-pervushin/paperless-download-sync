from __future__ import annotations

import re
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from paperless_import_common.browser import ChromeConfig, chrome_page, chrome_running

from .config import SchwabConfig


@contextmanager
def browser_page(config: SchwabConfig):
    """Use the same ordinary Chrome profile and extensions as the tax source."""
    browser = config.browser or ChromeConfig(
        profile=config.browser_profile,
        downloads_dir=config.catalog.parent / "browser-downloads",
        cdp_url=config.cdp_url,
        executable=config.chrome_executable,
        timeout_seconds=config.timeout_seconds,
        headless=config.headless,
    )
    with chrome_page(browser, hosts=("schwab.com",), login_url=config.login_url) as page:
        yield page


def manual_signin_pending(frame) -> bool:
    """Detect visible prompts without reading questions, answers or form values."""
    dialogs = frame.locator('[role="dialog"], [aria-modal="true"]')
    if any(item.is_visible() for item in dialogs.all()):
        return True
    headings = frame.get_by_text(re.compile(r"\bsecurity questions?\b", re.I))
    return any(item.is_visible() for item in headings.all())


def open_documents(page, config: SchwabConfig) -> None:
    from playwright.sync_api import Error as BrowserError
    deadline = time.monotonic() + config.login_timeout_seconds
    ready_since = None
    notified = False
    print("Complete Schwab sign-in and MFA in Chrome if requested.", flush=True)
    while time.monotonic() < deadline:
        if page.is_closed():
            raise RuntimeError("The Schwab browser tab was closed")
        blocked = False
        for frame in page.frames:
            try:
                if frame.is_detached():
                    continue
                if frame.get_by_text("We're unable to authorize your access.", exact=False).count():
                    raise RuntimeError("Schwab refused authorization. Stop and sign in through the configured login_url in ordinary Chrome")
                blocked = manual_signin_pending(frame) or blocked
            except BrowserError as exc:
                if "detached" not in str(exc).lower() and "context was destroyed" not in str(exc).lower():
                    raise
                blocked = True
        if blocked:
            ready_since = None
            if not notified:
                print("Complete or dismiss Security Questions and other sign-in dialogs in Chrome; waiting before accessing documents.", flush=True)
                notified = True
            page.wait_for_timeout(500)
            continue
        host = urlsplit(page.url).hostname
        if host == "client.schwab.com" and "/summary" in urlsplit(page.url).path:
            if ready_since is None:
                ready_since = time.monotonic()
            elif time.monotonic() - ready_since >= 1:
                page.goto(config.statements_url, wait_until="domcontentloaded")
                ready_since = None
        elif (host == "client.schwab.com" and "statements" in urlsplit(page.url).path
                and page.locator(config.selectors.account).count()):
            if ready_since is None:
                ready_since = time.monotonic()
            elif time.monotonic() - ready_since >= 1:
                return
        else:
            ready_since = None
        page.wait_for_timeout(500)
    raise TimeoutError("Schwab sign-in did not finish within login_timeout_seconds")
