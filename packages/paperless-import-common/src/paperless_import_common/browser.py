"""Ordinary Chrome sessions shared by source adapters; no vault access.

Playwright is imported lazily so the API/toolbox package does not require a
browser runtime for read-only Paperless operations.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


@dataclass(frozen=True)
class ChromeConfig:
    profile: Path
    downloads_dir: Path
    cdp_url: str = "http://127.0.0.1:9233"
    executable: str = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    timeout_seconds: int = 45
    headless: bool = False


def load_browser_config(data: dict, base: Path, legacy: dict | None = None, *, default_profile: str = ".state/browser-chrome") -> ChromeConfig:
    legacy = legacy or {}
    shared = data.get("browser", {})
    if not isinstance(shared, dict):
        raise ValueError("browser must be a mapping")
    def local(value):
        path = Path(value).expanduser()
        return path.resolve() if path.is_absolute() else (base / path).resolve()
    endpoint = str(shared.get("cdp_url", legacy.get("cdp_url", "http://127.0.0.1:9233"))).rstrip("/")
    parts = urlsplit(endpoint)
    if (parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port
            or parts.username or parts.password or parts.path or parts.query or parts.fragment):
        raise ValueError("browser.cdp_url must be http://127.0.0.1 with an explicit local port")
    timeout = int(shared.get("timeout_seconds", legacy.get("timeout_seconds", 45)))
    if timeout <= 0:
        raise ValueError("browser.timeout_seconds must be positive")
    return ChromeConfig(
        profile=local(shared.get("profile", legacy.get("browser_profile", default_profile))),
        downloads_dir=local(shared.get("downloads_dir", ".state/browser-downloads")),
        cdp_url=endpoint,
        executable=str(shared.get("chrome_executable", legacy.get("chrome_executable", ChromeConfig.executable))),
        timeout_seconds=timeout,
        headless=bool(shared.get("headless", legacy.get("headless", False))),
    )


def chrome_running(endpoint: str) -> bool:
    try:
        with urlopen(endpoint + "/json/version", timeout=2) as reply:
            return bool(json.load(reply).get("webSocketDebuggerUrl"))
    except (OSError, ValueError):
        return False


def host_matches(url: str, hosts: tuple[str, ...]) -> bool:
    host = urlsplit(url).hostname or ""
    return any(host == allowed or host.endswith("." + allowed) for allowed in hosts)


# Weak keys ensure leaving a source tab open does not retain previous drivers.
_downloads = weakref.WeakKeyDictionary()


@contextmanager
def chrome_page(config: ChromeConfig, *, hosts: tuple[str, ...], login_url: str, preferred_page=None):
    from playwright.sync_api import sync_playwright
    if not chrome_running(config.cdp_url):
        if config.headless:
            raise RuntimeError("Sign in using visible Chrome first; headless login is unsupported")
        config.profile.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(config.profile, 0o700)
        subprocess.Popen([
            config.executable, f"--user-data-dir={config.profile}",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={urlsplit(config.cdp_url).port}", login_url,
        ], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        deadline = time.monotonic() + 30
        while not chrome_running(config.cdp_url):
            if time.monotonic() >= deadline:
                raise RuntimeError("Chrome did not start. Launch the shared Chrome profile from Terminal as described in README.md")
            time.sleep(0.25)
    with sync_playwright() as playwright:
        # Avoid context-management commands unsupported by some ordinary Chrome
        # sessions. This also preserves extension and existing browser settings.
        browser = playwright.chromium.connect_over_cdp(config.cdp_url, no_defaults=True)
        context = browser.contexts[0]
        probe = context.new_page()
        try:
            probe.goto("chrome://version", wait_until="domcontentloaded")
            actual = Path(probe.locator("#profile_path").inner_text()).resolve()
            if actual.parent != config.profile.resolve():
                raise RuntimeError("The local CDP port belongs to another Chrome profile; use the configured shared profile or a different port")
        finally:
            probe.close()
        pages = [page for page in context.pages if host_matches(page.url, hosts)]
        preferred = [page for page in pages if preferred_page is not None and preferred_page(page)]
        page = (preferred or pages)[-1] if pages else context.new_page()
        page.set_default_timeout(config.timeout_seconds * 1000)
        _downloads[page] = RawDownloads(browser, config.downloads_dir, config.timeout_seconds)
        try:
            if not pages:
                page.goto(login_url, wait_until="domcontentloaded")
            yield page
        finally:
            _downloads.pop(page, None)
            # Disconnect only: the user's Chrome, tabs, extensions and unlocked
            # Bitwarden remain under the user's control.


class CapturedDownload:
    def __init__(self, path: Path):
        self.path = path

    def failure(self):
        return None

    def save_as(self, path: str | Path):
        destination = Path(path)
        shutil.copyfile(self.path, destination)
        os.chmod(destination, 0o600)
        self.path.unlink(missing_ok=True)

    def delete(self):
        self.path.unlink(missing_ok=True)


class RawDownloads:
    """Use browser CDP events when Playwright's page download event is absent."""
    def __init__(self, browser, directory: Path, timeout_seconds: int):
        self.browser, self.directory, self.timeout_seconds = browser, directory, timeout_seconds

    @contextmanager
    def expect(self, page):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        session = self.browser.new_browser_cdp_session()
        page_session = page.context.new_cdp_session(page)
        frame_tree = page_session.send("Page.getFrameTree")["frameTree"]
        def frame_ids(tree):
            return {tree["frame"]["id"]} | set().union(*(frame_ids(child) for child in tree.get("childFrames", [])))
        allowed_frames = frame_ids(frame_tree)
        page_session.detach()
        capture = type("PendingDownload", (), {"value": None})()
        state = {"guid": None, "done": False, "canceled": False}
        def began(event):
            if event.get("frameId") not in allowed_frames:
                return
            if state["guid"] is not None:
                raise RuntimeError("Multiple downloads started for one document")
            guid = event.get("guid", "")
            if not re.fullmatch(r"[A-Za-z0-9-]+", guid):
                raise RuntimeError("Invalid Chrome download identifier")
            state["guid"] = guid
        def progressed(event):
            if event.get("guid") != state["guid"]:
                return
            state["done"] = event.get("state") == "completed"
            state["canceled"] = event.get("state") == "canceled"
        session.on("Browser.downloadWillBegin", began)
        session.on("Browser.downloadProgress", progressed)
        configured = False
        try:
            session.send("Browser.setDownloadBehavior", {
                "behavior": "allowAndName", "downloadPath": str(self.directory.resolve()), "eventsEnabled": True,
            })
            configured = True
            yield capture
            deadline = time.monotonic() + self.timeout_seconds
            while not state["done"]:
                if state["canceled"]:
                    raise RuntimeError("Chrome canceled the PDF download")
                if time.monotonic() >= deadline:
                    raise TimeoutError("Chrome did not complete the PDF download")
                page.wait_for_timeout(50)
            path = self.directory / state["guid"]
            if not path.is_file():
                raise RuntimeError("Completed browser download file is missing")
            capture.value = CapturedDownload(path)
        except BaseException:
            if state["guid"] and not state["done"]:
                try: session.send("Browser.cancelDownload", {"guid": state["guid"]})
                except Exception: pass
            if state["guid"]:
                (self.directory / state["guid"]).unlink(missing_ok=True)
            raise
        finally:
            if configured:
                try: session.send("Browser.setDownloadBehavior", {"behavior": "default", "eventsEnabled": False})
                except Exception: pass
            session.detach()


def expect_download(page):
    try:
        manager = _downloads.get(page)
    except TypeError:
        manager = None
    return manager.expect(page) if manager is not None else page.expect_download()
