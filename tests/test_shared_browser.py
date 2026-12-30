from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from paperless_import_common import browser
from impots_paperless.config import load_config as tax_config
from schwab_documents.config import load_config as schwab_config


@pytest.mark.parametrize("url", ["https://client.schwab.com/app/accounts/summary/", "https://client.schwab.com/retail/accounts/statements/"])
@pytest.mark.parametrize("appears_at", [0, 0.5])
def test_security_questions_dialog_blocks_navigation_and_document_readiness(url, appears_at, monkeypatch, capsys):
    from schwab_documents import browser as source
    clock, calls = [0.0], []
    monkeypatch.setattr(source.time, "monotonic", lambda: clock[0])
    dialog = SimpleNamespace(is_visible=lambda: appears_at <= clock[0] < 1)
    empty = SimpleNamespace(count=lambda: 0, all=lambda: [])
    frame = SimpleNamespace(is_detached=lambda: False, get_by_text=lambda *_, **__: empty,
                            locator=lambda _: SimpleNamespace(all=lambda: [dialog]))
    page = SimpleNamespace(url=url, frames=[frame], is_closed=lambda: False,
                           locator=lambda _: SimpleNamespace(count=lambda: 1))

    def goto(target, **kwargs):
        assert clock[0] >= 1, "must not navigate away from a security prompt"
        calls.append("navigate")
        page.url = target

    page.goto = goto
    page.wait_for_timeout = lambda ms: clock.__setitem__(0, clock[0] + ms / 1000)
    config = SimpleNamespace(login_timeout_seconds=5, statements_url="https://client.schwab.com/retail/accounts/statements/",
                             selectors=SimpleNamespace(account="account"))
    source.open_documents(page, config)
    assert clock[0] >= 2
    assert calls == (["navigate"] if "/summary" in url else [])
    assert capsys.readouterr().out.count("Complete or dismiss Security Questions") == 1


def test_security_question_heading_blocks_even_without_a_dialog_role():
    from schwab_documents.browser import manual_signin_pending
    frame = SimpleNamespace(locator=lambda _: SimpleNamespace(all=lambda: []),
                            get_by_text=lambda _: SimpleNamespace(all=lambda: [SimpleNamespace(is_visible=lambda: True)]))
    assert manual_signin_pending(frame)


def test_both_sources_use_the_shared_chrome_profile_and_settings(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({
        "browser": {"profile": "shared-chrome", "cdp_url": "http://127.0.0.1:9333",
                    "downloads_dir": "private-downloads"},
        "impots_particuliers": {"browser_profile": "old-tax-profile"},
        "schwab": {"browser_profile": "old-schwab-profile"},
        "import": {"impots_particuliers": {}, "schwab": {}},
    }))
    tax = tax_config(path).impots
    schwab = schwab_config(path).schwab
    assert tax.browser == schwab.browser
    assert tax.browser_profile == schwab.browser_profile == tmp_path / "shared-chrome"
    assert tax.browser.cdp_url == schwab.cdp_url == "http://127.0.0.1:9333"
    assert tax.browser.downloads_dir == tmp_path / "private-downloads"


def test_only_requested_source_hosts_are_reused():
    assert browser.host_matches("https://cfspart.impots.gouv.fr/", ("impots.gouv.fr",))
    assert browser.host_matches("https://client.schwab.com/", ("schwab.com",))
    assert not browser.host_matches("https://evil-schwab.com/", ("schwab.com",))
    assert not browser.host_matches("https://schwab.com.example.net/", ("schwab.com",))


def test_remote_browser_control_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="127.0.0.1"):
        browser.load_browser_config({"browser": {"cdp_url": "http://192.0.2.1:9233"}}, tmp_path)


class ProtocolSession:
    def __init__(self):
        self.handlers = {}
        self.commands = []
        self.detached = False

    def send(self, command, params=None):
        self.commands.append((command, params))
        if command == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "source-frame"}}}
        return {}

    def on(self, name, handler):
        self.handlers[name] = handler

    def detach(self):
        self.detached = True


def fake_download_context(tmp_path, state="completed"):
    session, page_session = ProtocolSession(), ProtocolSession()
    context = SimpleNamespace(new_cdp_session=lambda page: page_session)
    page = SimpleNamespace(context=context, wait_for_timeout=lambda delay: None)
    manager = browser.RawDownloads(SimpleNamespace(new_browser_cdp_session=lambda: session), tmp_path / "downloads", 1)

    def trigger():
        session.handlers["Browser.downloadWillBegin"]({"guid": "other-tab", "frameId": "other-frame"})
        session.handlers["Browser.downloadWillBegin"]({"guid": "owned-guid", "frameId": "source-frame"})
        (manager.directory / "owned-guid").write_bytes(b"complete contents")
        session.handlers["Browser.downloadProgress"]({"guid": "owned-guid", "state": state})

    return manager, session, page, trigger


def test_raw_cdp_download_works_without_playwright_page_event_and_is_private(tmp_path):
    manager, session, page, trigger = fake_download_context(tmp_path)
    with manager.expect(page) as capture:
        trigger()
    destination = tmp_path / "saved.pdf"
    capture.value.save_as(destination)
    assert destination.read_bytes() == b"complete contents"
    assert not (manager.directory / "owned-guid").exists()
    assert destination.stat().st_mode & 0o777 == 0o600
    commands = [command for command, _ in session.commands]
    assert commands.count("Browser.setDownloadBehavior") == 2
    assert session.commands[0][1].get("browserContextId") is None
    assert session.commands[-1][1]["behavior"] == "default"
    assert session.detached


def test_canceled_raw_download_is_not_published_and_defaults_are_restored(tmp_path):
    manager, session, page, trigger = fake_download_context(tmp_path, "canceled")
    with pytest.raises(RuntimeError, match="canceled"):
        with manager.expect(page):
            trigger()
    assert not (manager.directory / "owned-guid").exists()
    assert session.commands[-1][1]["behavior"] == "default"
    assert session.detached


def test_rejected_schwab_request_removes_raw_download_without_publishing(tmp_path):
    from contextlib import contextmanager
    from schwab_documents.downloader import download_row, parse_documents
    from test_schwab_documents import item

    path = tmp_path / "config.yaml"
    path.write_text("{}")
    config = schwab_config(path).schwab
    guid_path = tmp_path / "download-guid"
    guid_path.write_bytes(b"not the requested document")

    @contextmanager
    def request(*args):
        yield SimpleNamespace(value=SimpleNamespace(post_data_json={
            "documentId": "other", "downloadFileType": "PDF",
        }))

    @contextmanager
    def download(*args):
        yield SimpleNamespace(value=browser.CapturedDownload(guid_path))

    page = SimpleNamespace(expect_request=request, expect_download=download)
    row = SimpleNamespace(locator=lambda selector: SimpleNamespace(press=lambda key: None))
    catalog = SimpleNamespace(store=lambda *args: pytest.fail("must not publish a rejected download"))
    document = parse_documents({"documents": [item()]})[0]
    with pytest.raises(RuntimeError, match="does not match"):
        download_row(page, row, document, config, catalog)
    assert not guid_path.exists()


def test_shared_chrome_rejects_another_profile_without_touching_existing_tabs(tmp_path, monkeypatch):
    import playwright.sync_api
    config = browser.ChromeConfig(profile=tmp_path / "expected", downloads_dir=tmp_path / "downloads")
    probe = SimpleNamespace(
        goto=lambda *args, **kwargs: None,
        locator=lambda selector: SimpleNamespace(inner_text=lambda: str(tmp_path / "another/Default")),
        close=lambda: closed.append("probe"),
    )
    closed, calls = [], []
    context = SimpleNamespace(new_page=lambda: probe, pages=[SimpleNamespace(url="https://example.net")])
    instance = SimpleNamespace(contexts=[context])

    def connect(endpoint, **kwargs):
        calls.append(kwargs)
        return instance

    class Runtime:
        def __enter__(self):
            return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=connect))
        def __exit__(self, *args):
            pass

    monkeypatch.setattr(browser, "chrome_running", lambda endpoint: True)
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", Runtime)
    with pytest.raises(RuntimeError, match="another Chrome profile"):
        with browser.chrome_page(config, hosts=("schwab.com",), login_url="https://schwab.com/nvidia"):
            raise AssertionError("must not use a foreign profile")
    assert calls == [{"no_defaults": True}]
    assert closed == ["probe"]
