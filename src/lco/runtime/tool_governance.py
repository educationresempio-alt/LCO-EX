"""Capability and process policy for productized tools."""
from __future__ import annotations

import re
import subprocess
import time
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path


class ToolCategory(StrEnum):
    FILESYSTEM = "filesystem"
    CODING = "coding"
    SHELL = "shell"
    POWERSHELL = "powershell"
    BROWSER_CDP = "browser_cdp"


@dataclass(frozen=True)
class ToolPolicy:
    category: ToolCategory
    safety_level: str
    workspace_only: bool
    timeout_seconds: float
    cancellable: bool
    allowed_commands: tuple[str, ...] = ()


@dataclass(frozen=True)
class ToolResult:
    category: ToolCategory
    status: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    duration_ms: float = 0.0
    files_changed: tuple[str, ...] = ()
    error: str = ""

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["category"] = self.category.value
        payload["files_changed"] = list(self.files_changed)
        return payload


class ToolGovernance:
    _BLOCKED = re.compile(r"(remove-item|del\s|erase\s|format-volume|invoke-webrequest|start-bitstransfer|set-net|netsh|reg\s|credential|password|token)", re.I)

    def __init__(self, workspace: Path, policies: tuple[ToolPolicy, ...] | None = None) -> None:
        self.workspace = workspace.resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.policies = {item.category: item for item in (policies or self.default_policies())}
        self._process: subprocess.Popen[str] | None = None

    @staticmethod
    def default_policies() -> tuple[ToolPolicy, ...]:
        return (
            ToolPolicy(ToolCategory.FILESYSTEM, "LOW", True, 30.0, True),
            ToolPolicy(ToolCategory.CODING, "MEDIUM", True, 900.0, True),
            ToolPolicy(ToolCategory.SHELL, "MEDIUM", True, 60.0, True, ("python", "git")),
            ToolPolicy(ToolCategory.POWERSHELL, "MEDIUM", True, 60.0, True, ("Write-Output", "Set-Content", "Get-ChildItem", "Test-Path")),
            ToolPolicy(ToolCategory.BROWSER_CDP, "MEDIUM", True, 60.0, True),
        )

    def authorize(self, category: ToolCategory | str, path: Path | None = None) -> ToolPolicy:
        policy = self.policies[ToolCategory(category)]
        if path is not None and policy.workspace_only:
            target = path.expanduser().resolve()
            try:
                target.relative_to(self.workspace)
            except ValueError as exc:
                raise PermissionError("tool path outside authorized workspace") from exc
        return policy

    def run_powershell(self, script: Path, *, timeout_seconds: float | None = None) -> ToolResult:
        policy = self.authorize(ToolCategory.POWERSHELL, script)
        source = script.resolve()
        if not source.is_file():
            return ToolResult(ToolCategory.POWERSHELL, "REJECTED", error="script does not exist")
        text = source.read_text(encoding="utf-8")
        if self._BLOCKED.search(text):
            return ToolResult(ToolCategory.POWERSHELL, "REJECTED", error="PowerShell command is outside the allowlist")
        if not any(command.casefold() in text.casefold() for command in policy.allowed_commands):
            return ToolResult(ToolCategory.POWERSHELL, "REJECTED", error="no allowlisted PowerShell command found")
        before = self._manifest()
        started = time.perf_counter()
        command = ("powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(source))
        try:
            self._process = subprocess.Popen(command, cwd=self.workspace, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", close_fds=True)
            stdout, stderr = self._process.communicate(timeout=timeout_seconds or policy.timeout_seconds)
            code = self._process.returncode
            status = "PASS" if code == 0 else "FAILED"
            return ToolResult(ToolCategory.POWERSHELL, status, stdout[-64_000:], stderr[-64_000:], code, round((time.perf_counter() - started) * 1000, 2), tuple(sorted(self._manifest() - before)))
        except subprocess.TimeoutExpired:
            self.stop()
            return ToolResult(ToolCategory.POWERSHELL, "TIMEOUT", duration_ms=round((time.perf_counter() - started) * 1000, 2), error="PowerShell timeout")
        except OSError as exc:
            return ToolResult(ToolCategory.POWERSHELL, "ERROR", duration_ms=round((time.perf_counter() - started) * 1000, 2), error=str(exc))
        finally:
            self._process = None

    def stop(self) -> None:
        process = self._process
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
        self._process = None

    def _manifest(self) -> set[str]:
        return {str(path.relative_to(self.workspace)) for path in self.workspace.rglob("*") if path.is_file()}


__all__ = ["ToolCategory", "ToolGovernance", "ToolPolicy", "ToolResult"]
