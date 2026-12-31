from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from lco.automation import (
    BrowserAction,
    BrowserActionType,
    BrowserAutomationError,
    BrowserPolicy,
    ChromeCdpWorker,
    DesktopAction,
    DesktopActionType,
    DesktopAutomationError,
    DesktopController,
)


class _Site(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/download":
            body = b"verified browser download\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header(
                "Content-Disposition", 'attachment; filename="evidence.txt"'
            )
        else:
            body = (
                b"<!doctype html><title>LCO Browser Fixture</title>"
                b"<label>Query <input id='query'></label>"
                b"<button id='run' onclick=\"document.querySelector('#result')."
                b"textContent=document.querySelector('#query').value\">Run</button>"
                b"<p id='result'></p><a id='download' href='/download'>Download</a>"
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        return


@pytest.fixture
def local_site() -> str:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_browser_worker_real_cdp_actions_and_download(
    tmp_path: Path, local_site: str
) -> None:
    policy = BrowserPolicy(
        ("127.0.0.1",),
        tmp_path / "state",
        tmp_path / "downloads",
        visible=False,
        timeout_seconds=15,
    )
    with ChromeCdpWorker(policy) as worker:
        opened = worker.execute(BrowserAction(BrowserActionType.OPEN, url=local_site))
        typed = worker.execute(
            BrowserAction(BrowserActionType.TYPE, selector="#query", value="LCO")
        )
        clicked = worker.execute(
            BrowserAction(BrowserActionType.CLICK, selector="#run")
        )
        downloaded = worker.execute(
            BrowserAction(BrowserActionType.DOWNLOAD, selector="#download")
        )
        assert worker._evaluate("document.querySelector('#result').textContent") == "LCO"
    assert opened.status == typed.status == clicked.status == downloaded.status == "PASS"
    assert downloaded.proof["bytes"] > 0
    assert len(downloaded.proof["sha256"]) == 64
    assert Path(downloaded.screenshot_after).is_file()


def test_browser_worker_denies_domains_and_upload_without_consent(tmp_path: Path) -> None:
    worker = ChromeCdpWorker(
        BrowserPolicy(("example.test",), tmp_path / "state", tmp_path / "downloads")
    )
    with pytest.raises(BrowserAutomationError, match="not allowlisted"):
        worker.navigate("https://outside.test/")
    with pytest.raises(BrowserAutomationError, match="explicit consent"):
        worker._execute_once(
            BrowserAction(
                BrowserActionType.UPLOAD,
                selector="input",
                value=str(tmp_path / "file.txt"),
            )
        )


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows-only controller")
def test_desktop_controller_pause_stop_screenshot_and_key_policy(tmp_path: Path) -> None:
    controller = DesktopController(tmp_path, indicator=False)
    assert controller.windows()
    screenshot = controller.execute(DesktopAction(DesktopActionType.SCREENSHOT))
    assert screenshot.status == "PASS"
    assert Path(screenshot.screenshot).stat().st_size > 54
    denied = controller.execute(DesktopAction(DesktopActionType.KEY, value="DELETE"))
    assert denied.status == "FAILED"
    controller.pause()
    with pytest.raises(DesktopAutomationError, match="paused"):
        controller.execute(DesktopAction(DesktopActionType.MOVE, x=1, y=1))
    controller.resume()
    controller.stop()
    with pytest.raises(DesktopAutomationError, match="stopped"):
        controller.execute(DesktopAction(DesktopActionType.MOVE, x=1, y=1))
