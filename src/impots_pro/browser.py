from __future__ import annotations

import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from paperless_import_common.browser import chrome_page

from .config import ProConfig


HOSTS = ("cfspro.impots.gouv.fr", "cfspro-idp.impots.gouv.fr")


def is_account_page(page) -> bool:
    url = urlsplit(page.url)
    return (url.hostname == HOSTS[0] and url.path.startswith("/adelie2mapi/")
            and bool(page.locator('form[id="menuForm"]').count()))


@contextmanager
def browser_page(config: ProConfig):
    with chrome_page(config.browser, hosts=HOSTS, login_url=config.login_url,
                     preferred_page=is_account_page) as page:
        yield page


def open_account(page, config: ProConfig):
    print("Complete impots pro sign-in and security code in shared Chrome if requested.", flush=True)
    deadline = time.monotonic() + config.login_timeout_seconds
    opened = False
    while time.monotonic() < deadline:
        if page.is_closed():
            raise RuntimeError("The impots pro browser tab was closed")
        accounts = [tab for tab in page.context.pages if is_account_page(tab)]
        if accounts:
            return accounts[-1]
        if not opened and urlsplit(page.url).hostname == HOSTS[0]:
            links = page.get_by_role("link", name="Compte fiscal", exact=True)
            for link in links.all():
                if link.is_visible():
                    link.click()
                    opened = True
                    break
        page.wait_for_timeout(250)
    raise TimeoutError("Impots pro sign-in or Compte fiscal access did not finish in time")
