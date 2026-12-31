"""Dependency-free, governed Chrome DevTools Protocol browser worker.

The worker deliberately uses a fresh browser profile and a localhost-only CDP
socket.  It never reads an existing browser profile, cookie store or password.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import socket
import struct
import subprocess
import time
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen
from uuid import uuid4

from .activity import (
    ComputerActivityBus,
    ComputerActivityEvent,
    ComputerActivityEventType,
    ComputerActivityState,
    GLOBAL_COMPUTER_ACTIVITY_BUS,
)


class BrowserAutomationError(RuntimeError):
    """A browser action was rejected or could not be verified."""


class BrowserActionType(StrEnum):
    OPEN = "OPEN"
    SEARCH = "SEARCH"
    CLICK = "CLICK"
    DOUBLE_CLICK = "DOUBLE_CLICK"
    TYPE = "TYPE"
    SELECT = "SELECT"
    CHECK = "CHECK"
    SCROLL = "SCROLL"
    DOWNLOAD = "DOWNLOAD"
    UPLOAD = "UPLOAD"
    SCREENSHOT = "SCREENSHOT"
    PDF = "PDF"


@dataclass(frozen=True)
class BrowserPolicy:
    allowed_domains: tuple[str, ...]
    state_dir: Path
    download_dir: Path
    allowed_upload_roots: tuple[Path, ...] = ()
    visible: bool = True
    timeout_seconds: float = 30.0
    max_download_bytes: int = 25 * 1024 * 1024
    allow_upload: bool = False

    def validate(self) -> "BrowserPolicy":
        if not self.allowed_domains or self.timeout_seconds <= 0:
            raise BrowserAutomationError("browser domain allowlist is required")
        if self.max_download_bytes < 1:
            raise BrowserAutomationError("invalid download limit")
        return self


@dataclass(frozen=True)
class BrowserAction:
    action: BrowserActionType
    url: str = ""
    selector: str = ""
    value: str = ""
    query: str = ""
    consent: bool = False
    conversation_id: str = ""
    request_id: str = ""
    turn_id: str = ""
    action_id: str = ""


@dataclass(frozen=True)
class BrowserActionResult:
    action: str
    url_before: str
    url_after: str
    selector: str
    element_found: bool
    screenshot_before: str
    screenshot_after: str
    status: str
    error: str
    duration_ms: float
    retries: int
    proof: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class _JsonWebSocket:
    def __init__(self, url: str, timeout: float) -> None:
        parsed = urlparse(url)
        if parsed.scheme != "ws" or parsed.hostname not in {"127.0.0.1", "localhost"}:
            raise BrowserAutomationError("CDP socket must be localhost-only")
        self.sock = socket.create_connection(
            (parsed.hostname, parsed.port or 80), timeout=timeout
        )
        self.sock.settimeout(timeout)
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(request.encode("ascii"))
        response = self._read_until(b"\r\n\r\n")
        if b" 101 " not in response.split(b"\r\n", 1)[0]:
            raise BrowserAutomationError("CDP WebSocket handshake failed")

    def _read_until(self, marker: bytes) -> bytes:
        data = bytearray()
        while marker not in data:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise BrowserAutomationError("CDP socket closed")
            data.extend(chunk)
        return bytes(data)

    def _read_exact(self, size: int) -> bytes:
        data = bytearray()
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise BrowserAutomationError("CDP socket closed")
            data.extend(chunk)
        return bytes(data)

    def send_json(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        mask = secrets.token_bytes(4)
        length = len(raw)
        header = bytearray([0x81])
        if length < 126:
            header.append(0x80 | length)
        elif length <= 0xFFFF:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        header.extend(mask)
        header.extend(byte ^ mask[index % 4] for index, byte in enumerate(raw))
        self.sock.sendall(header)

    def receive_json(self) -> dict[str, Any]:
        fragments = bytearray()
        while True:
            first, second = self._read_exact(2)
            opcode = first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if second & 0x80 else b""
            payload = bytearray(self._read_exact(length))
            if mask:
                for index in range(len(payload)):
                    payload[index] ^= mask[index % 4]
            if opcode == 0x8:
                raise BrowserAutomationError("CDP socket closed")
            if opcode == 0x9:
                self._send_control(0xA, bytes(payload))
                continue
            if opcode in {0x0, 0x1}:
                fragments.extend(payload)
                if first & 0x80:
                    value = json.loads(fragments.decode("utf-8"))
                    if not isinstance(value, dict):
                        raise BrowserAutomationError("invalid CDP message")
                    return value

    def _send_control(self, opcode: int, payload: bytes) -> None:
        mask = secrets.token_bytes(4)
        frame = bytearray([0x80 | opcode, 0x80 | len(payload)])
        frame.extend(mask)
        frame.extend(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.sock.sendall(frame)

    def close(self) -> None:
        try:
            self._send_control(0x8, b"")
        except OSError:
            pass
        self.sock.close()


class ChromeCdpWorker:
    """Visible browser worker with deterministic evidence and strict allowlists."""

    def __init__(
        self,
        policy: BrowserPolicy,
        *,
        activity_bus: ComputerActivityBus | None = None,
    ) -> None:
        self.policy = policy.validate()
        self.session_id = f"browser-{uuid4().hex[:12]}"
        self.root = self.policy.state_dir.resolve() / self.session_id
        self.profile = self.root / "profile"
        self.evidence = self.root / "evidence"
        self.downloads = self.policy.download_dir.resolve()
        for path in (self.profile, self.evidence, self.downloads):
            path.mkdir(parents=True, exist_ok=True)
        self.process: subprocess.Popen[bytes] | None = None
        self.ws: _JsonWebSocket | None = None
        self._message_id = 0
        self._events: list[dict[str, Any]] = []
        self.port = 0
        self.activity_bus = activity_bus or GLOBAL_COMPUTER_ACTIVITY_BUS

    @staticmethod
    def discover() -> Path:
        candidates = (
            Path(os.environ.get("PROGRAMFILES", "")) / "Google/Chrome/Application/chrome.exe",
            Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft/Edge/Application/msedge.exe",
            Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft/Edge/Application/msedge.exe",
        )
        for candidate in candidates:
            if candidate.is_file():
                return candidate.resolve()
        raise BrowserAutomationError("no supported Chrome or Edge executable found")

    def start(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        self.port = self._free_port()
        executable = self.discover()
        command = [
            str(executable),
            f"--remote-debugging-port={self.port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={self.profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-features=Translate",
            "--new-window",
            "about:blank",
        ]
        if not self.policy.visible:
            command.insert(-2, "--headless=new")
        self.process = subprocess.Popen(
            command,
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        deadline = time.monotonic() + self.policy.timeout_seconds
        page: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise BrowserAutomationError("browser exited during startup")
            try:
                pages = self._http_json(f"http://127.0.0.1:{self.port}/json/list")
                page = next(
                    (
                        item
                        for item in pages
                        if isinstance(item, dict)
                        and item.get("type") == "page"
                        and item.get("webSocketDebuggerUrl")
                    ),
                    None,
                )
                if page is not None:
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        if page is None:
            self.stop()
            raise BrowserAutomationError("browser CDP endpoint did not become ready")
        self.ws = _JsonWebSocket(
            str(page["webSocketDebuggerUrl"]), self.policy.timeout_seconds
        )
        self._command("Page.enable")
        self._command("Runtime.enable")
        self._command("Network.enable")
        self._command(
            "Browser.setDownloadBehavior",
            {"behavior": "allow", "downloadPath": str(self.downloads)},
        )

    def execute(self, action: BrowserAction, *, retries: int = 1) -> BrowserActionResult:
        session = self.activity_bus.begin_session(
            conversation_id=action.conversation_id,
            request_id=action.request_id or f"{self.session_id}-{int(time.time() * 1000)}",
            turn_id=action.turn_id,
            action_id=action.action_id or action.action.value,
            application="Chrome/Edge",
            target=action.url or action.selector or action.query,
        )
        self.activity_bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_STARTED,
                "RUNNING",
                "Controllo del browser avviato",
                turn_id=session.turn_id,
                application="Chrome/Edge",
                target=action.url or action.selector or action.query,
                input_type="browser",
                state=(
                    ComputerActivityState.THINKING
                    if action.action is BrowserActionType.SCREENSHOT
                    else ComputerActivityState.CONTROLLING
                ),
            )
        )
        try:
            self.start()
        except (BrowserAutomationError, OSError, TimeoutError) as exc:
            self.activity_bus.end_session(verified=False, message=str(exc))
            raise
        self.activity_bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.APPLICATION_OPENED,
                "RUNNING",
                "Browser avviato",
                turn_id=session.turn_id,
                application="Chrome/Edge",
                target=action.url or action.selector or action.query,
                input_type="browser",
                state=(
                    ComputerActivityState.THINKING
                    if action.action is BrowserActionType.SCREENSHOT
                    else ComputerActivityState.CONTROLLING
                ),
            )
        )
        started = time.perf_counter()
        try:
            before_url = self.current_url()
            before = self.screenshot("before")
        except (BrowserAutomationError, OSError, TimeoutError) as exc:
            self.activity_bus.end_session(verified=False, message=str(exc))
            raise
        error = ""
        found = False
        proof: dict[str, Any] = {}
        attempts = 0
        for attempts in range(retries + 1):
            try:
                found, proof = self._execute_once(action)
                break
            except (BrowserAutomationError, OSError, TimeoutError) as exc:
                error = str(exc)
                if attempts >= retries:
                    after_url = self.current_url()
                    after = self.screenshot("error")
                    result = BrowserActionResult(
                        action.action.value,
                        before_url,
                        after_url,
                        action.selector,
                        False,
                        str(before),
                        str(after),
                        "FAILED",
                        error,
                        round((time.perf_counter() - started) * 1000, 2),
                        attempts,
                        {},
                    )
                    self.activity_bus.end_session(verified=False, message=error)
                    return result
                time.sleep(0.2)
        try:
            after_url = self.current_url()
            self._assert_allowed(after_url)
            after = self.screenshot("after")
        except (BrowserAutomationError, OSError, TimeoutError) as exc:
            self.activity_bus.end_session(verified=False, message=str(exc))
            raise
        result = BrowserActionResult(
            action.action.value,
            before_url,
            after_url,
            action.selector,
            found,
            str(before),
            str(after),
            "PASS",
            "",
            round((time.perf_counter() - started) * 1000, 2),
            attempts,
            proof,
        )
        self.activity_bus.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                self._activity_event_type(action.action),
                "RUNNING",
                self._activity_message(action.action),
                turn_id=session.turn_id,
                application="Chrome/Edge",
                target=action.url or action.selector or action.query,
                input_type="browser",
                state=(
                    ComputerActivityState.THINKING
                    if action.action is BrowserActionType.SCREENSHOT
                    else ComputerActivityState.CONTROLLING
                ),
            )
        )
        self.activity_bus.end_session(verified=True, message="Risultato browser verificato")
        return result

    @staticmethod
    def _activity_event_type(action: BrowserActionType) -> ComputerActivityEventType:
        if action in {BrowserActionType.CLICK, BrowserActionType.DOUBLE_CLICK, BrowserActionType.CHECK}:
            return ComputerActivityEventType.CLICK_PERFORMED
        if action is BrowserActionType.TYPE:
            return ComputerActivityEventType.TEXT_TYPED
        if action is BrowserActionType.SCROLL:
            return ComputerActivityEventType.PAGE_SCROLLED
        if action in {BrowserActionType.OPEN, BrowserActionType.SEARCH}:
            return ComputerActivityEventType.BROWSER_NAVIGATED
        return ComputerActivityEventType.SCREENSHOT_CAPTURED

    @staticmethod
    def _activity_message(action: BrowserActionType) -> str:
        return {
            BrowserActionType.CLICK: "Clic eseguito nel browser",
            BrowserActionType.DOUBLE_CLICK: "Doppio clic eseguito nel browser",
            BrowserActionType.CHECK: "Controllo eseguito nel browser",
            BrowserActionType.TYPE: "Testo inserito nel browser",
            BrowserActionType.SCROLL: "Pagina fatta scorrere",
            BrowserActionType.OPEN: "Pagina aperta",
            BrowserActionType.SEARCH: "Ricerca avviata",
        }.get(action, "Azione browser eseguita")

    def _execute_once(self, action: BrowserAction) -> tuple[bool, dict[str, Any]]:
        if action.action is BrowserActionType.OPEN:
            self.navigate(action.url)
            return True, {"title": self.title(), "url": self.current_url()}
        if action.action is BrowserActionType.SEARCH:
            if not action.url or not action.query:
                raise BrowserAutomationError("search URL and query are required")
            separator = "&" if "?" in action.url else "?"
            self.navigate(f"{action.url}{separator}q={quote_plus(action.query)}")
            return True, {"title": self.title(), "query": action.query}
        if action.action in {
            BrowserActionType.CLICK,
            BrowserActionType.DOUBLE_CLICK,
            BrowserActionType.CHECK,
        }:
            box = self._element_box(action.selector)
            clicks = 2 if action.action is BrowserActionType.DOUBLE_CLICK else 1
            self._click(box[0], box[1], clicks)
            return True, {"point": [box[0], box[1]], "clicks": clicks}
        if action.action is BrowserActionType.TYPE:
            box = self._element_box(action.selector)
            self._click(box[0], box[1], 1)
            self._command(
                "Runtime.evaluate",
                {
                    "expression": (
                        "(()=>{const e=document.querySelector("
                        f"{json.dumps(action.selector)});"
                        "if(!e)return false;e.focus();e.value='';"
                        "e.dispatchEvent(new Event('input',{bubbles:true}));return true})()"
                    ),
                    "returnByValue": True,
                },
            )
            self._command("Input.insertText", {"text": action.value})
            return True, {"characters": len(action.value)}
        if action.action is BrowserActionType.SELECT:
            result = self._evaluate(
                "(()=>{const e=document.querySelector("
                f"{json.dumps(action.selector)});if(!e)return false;"
                f"e.value={json.dumps(action.value)};"
                "e.dispatchEvent(new Event('change',{bubbles:true}));return true})()"
            )
            if result is not True:
                raise BrowserAutomationError("select element not found")
            return True, {"value": action.value}
        if action.action is BrowserActionType.SCROLL:
            amount = int(action.value or "600")
            self._evaluate(f"window.scrollBy(0,{amount});true")
            return True, {"scroll_y": amount}
        if action.action is BrowserActionType.DOWNLOAD:
            before = {path.name for path in self.downloads.iterdir() if path.is_file()}
            box = self._element_box(action.selector)
            self._click(box[0], box[1], 1)
            downloaded = self._wait_download(before)
            return True, {
                "download": str(downloaded),
                "bytes": downloaded.stat().st_size,
                "sha256": hashlib.sha256(downloaded.read_bytes()).hexdigest(),
            }
        if action.action is BrowserActionType.UPLOAD:
            if not self.policy.allow_upload or not action.consent:
                raise BrowserAutomationError("upload requires explicit consent")
            upload = Path(action.value).expanduser().resolve()
            if not upload.is_file() or not any(
                upload.is_relative_to(root.resolve())
                for root in self.policy.allowed_upload_roots
            ):
                raise BrowserAutomationError("upload path is not allowlisted")
            document = self._command("DOM.getDocument", {"depth": 1})
            node = self._command(
                "DOM.querySelector",
                {
                    "nodeId": document["result"]["root"]["nodeId"],
                    "selector": action.selector,
                },
            )["result"]["nodeId"]
            if not node:
                raise BrowserAutomationError("upload input not found")
            self._command("DOM.setFileInputFiles", {"nodeId": node, "files": [str(upload)]})
            return True, {"file_name": upload.name, "bytes": upload.stat().st_size}
        if action.action is BrowserActionType.SCREENSHOT:
            return True, {"screenshot": str(self.screenshot("requested"))}
        if action.action is BrowserActionType.PDF:
            data = self._command("Page.printToPDF", {"printBackground": True})
            target = self.evidence / f"{int(time.time() * 1000)}-page.pdf"
            target.write_bytes(base64.b64decode(data["result"]["data"]))
            return True, {"pdf": str(target), "bytes": target.stat().st_size}
        raise BrowserAutomationError(f"unsupported browser action: {action.action}")

    def navigate(self, url: str) -> None:
        self._assert_allowed(url)
        self._command("Page.navigate", {"url": url})
        self._wait_for_load()
        final = self.current_url()
        try:
            self._assert_allowed(final)
        except BrowserAutomationError:
            self._command("Page.stopLoading")
            self._command("Page.navigate", {"url": "about:blank"})
            raise

    def current_url(self) -> str:
        value = self._evaluate("location.href")
        return str(value or "about:blank")

    def title(self) -> str:
        return str(self._evaluate("document.title") or "")

    def page_text(self, *, max_chars: int = 200_000) -> str:
        """Return bounded visible text for governed read-only workflows."""
        if max_chars < 1:
            raise ValueError("max_chars must be positive")
        value = self._evaluate("document.body ? document.body.innerText : ''")
        return str(value or "")[:max_chars]

    def screenshot(self, label: str) -> Path:
        payload = self._command(
            "Page.captureScreenshot",
            {"format": "png", "fromSurface": True, "captureBeyondViewport": False},
        )
        target = self.evidence / f"{int(time.time() * 1000)}-{label}.png"
        target.write_bytes(base64.b64decode(payload["result"]["data"]))
        return target

    def _element_box(self, selector: str) -> tuple[float, float]:
        document = self._command("DOM.getDocument", {"depth": 1})
        root_id = document["result"]["root"]["nodeId"]
        result = self._command(
            "DOM.querySelector", {"nodeId": root_id, "selector": selector}
        )
        node_id = int(result["result"].get("nodeId", 0))
        if node_id <= 0:
            raise BrowserAutomationError(f"element not found: {selector}")
        model = self._command("DOM.getBoxModel", {"nodeId": node_id})
        quad = model["result"]["model"]["content"]
        x = (float(quad[0]) + float(quad[2]) + float(quad[4]) + float(quad[6])) / 4
        y = (float(quad[1]) + float(quad[3]) + float(quad[5]) + float(quad[7])) / 4
        return x, y

    def _click(self, x: float, y: float, count: int) -> None:
        self._command(
            "Input.dispatchMouseEvent",
            {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": count},
        )
        self._command(
            "Input.dispatchMouseEvent",
            {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": count},
        )

    def _evaluate(self, expression: str) -> Any:
        payload = self._command(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        return payload.get("result", {}).get("result", {}).get("value")

    def _wait_for_load(self) -> None:
        deadline = time.monotonic() + self.policy.timeout_seconds
        while time.monotonic() < deadline:
            if any(event.get("method") == "Page.loadEventFired" for event in self._events):
                self._events = [
                    event
                    for event in self._events
                    if event.get("method") != "Page.loadEventFired"
                ]
                return
            state = self._evaluate("document.readyState")
            if state == "complete":
                return
            time.sleep(0.1)
        raise BrowserAutomationError("page load timed out")

    def _wait_download(self, before: set[str]) -> Path:
        deadline = time.monotonic() + self.policy.timeout_seconds
        while time.monotonic() < deadline:
            candidates = [
                path
                for path in self.downloads.iterdir()
                if path.is_file()
                and path.name not in before
                and not path.name.endswith((".crdownload", ".tmp"))
            ]
            if candidates:
                target = max(candidates, key=lambda item: item.stat().st_mtime)
                size = target.stat().st_size
                if size <= 0:
                    raise BrowserAutomationError("download is empty")
                if size > self.policy.max_download_bytes:
                    raise BrowserAutomationError("download exceeds policy limit")
                return target
            time.sleep(0.2)
        raise BrowserAutomationError("download did not complete")

    def _command(
        self, method: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if self.ws is None:
            raise BrowserAutomationError("browser is not started")
        self._message_id += 1
        message_id = self._message_id
        self.ws.send_json({"id": message_id, "method": method, "params": params or {}})
        while True:
            message = self.ws.receive_json()
            if message.get("id") == message_id:
                if "error" in message:
                    raise BrowserAutomationError(
                        str(message["error"].get("message", "CDP command failed"))
                    )
                return message
            self._events.append(message)

    def _assert_allowed(self, url: str) -> None:
        if url in {"", "about:blank"}:
            return
        parsed = urlparse(url)
        host = (parsed.hostname or "").casefold()
        if parsed.scheme not in {"http", "https"}:
            raise BrowserAutomationError("only HTTP(S) navigation is allowed")
        if not any(
            host == domain.casefold().lstrip(".")
            or host.endswith("." + domain.casefold().lstrip("."))
            for domain in self.policy.allowed_domains
        ):
            raise BrowserAutomationError(f"domain is not allowlisted: {host}")

    @staticmethod
    def _http_json(url: str) -> list[dict[str, Any]]:
        with urlopen(Request(url, method="GET"), timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, list):
            raise ValueError("CDP list response is invalid")
        return payload

    @staticmethod
    def _free_port() -> int:
        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1", 0))
            return int(candidate.getsockname()[1])

    def stop(self) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                subprocess.run(
                    ("taskkill.exe", "/PID", str(self.process.pid), "/T", "/F"),
                    capture_output=True,
                    check=False,
                    timeout=10,
                )
        self.process = None

    def __enter__(self) -> "ChromeCdpWorker":
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
