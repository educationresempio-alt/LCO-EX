"""Codex official-client bridge with safe launcher diagnostics."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .contracts import AdapterRequest, AdapterResult, CapabilityTier, OfficialClientAdapter, ProviderCapabilityRecord

class CodexLauncherError(RuntimeError):
    """A launcher cannot be used without changing host security settings."""

@dataclass(frozen=True)
class CodexLauncher:
    path: str
    kind: str

class CodexLauncherResolver:
    def resolve(self) -> CodexLauncher:
        user_cmd = Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd"
        path = str(user_cmd) if user_cmd.exists() else shutil.which("codex")
        if not path:
            raise CodexLauncherError("codex launcher not found on PATH")
        normalized = os.path.normcase(path)
        if "\\windowsapps\\" in normalized:
            raise CodexLauncherError("Codex AppX executable is not a user launcher")
        suffix = Path(path).suffix.casefold()
        return CodexLauncher(path, {".cmd": "CMD", ".bat": "CMD", ".ps1": "PS1", ".exe": "EXE"}.get(suffix, "ALIAS"))

class CodexCliAdapter:
    provider_id = "codex-cli"
    def __init__(self, resolver: CodexLauncherResolver | None = None, cwd: Path | None = None) -> None:
        self.resolver = resolver or CodexLauncherResolver()
        self.cwd = cwd or Path.cwd()
    def preflight(self) -> dict[str, object]:
        try:
            launcher = self.resolver.resolve()
        except CodexLauncherError as exc:
            return {"available": False, "reason": str(exc)}
        return {"available": True, "launcher": launcher.path, "kind": launcher.kind}
    def diagnose(self, args: tuple[str, ...] = ("--version",)) -> dict[str, object]:
        launcher = self.resolver.resolve()
        command = [launcher.path, *args]
        try:
            completed = subprocess.run(command, cwd=self.cwd, capture_output=True, text=True, timeout=10, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return {"available": False, "launcher": launcher.path, "kind": launcher.kind, "error": str(exc)}
        return {"available": completed.returncode == 0, "launcher": launcher.path, "kind": launcher.kind, "exit_code": completed.returncode, "stdout": completed.stdout[:500], "stderr": completed.stderr[:500]}

    def execute(self, request: AdapterRequest) -> AdapterResult:
        request.validate()
        if request.consent_required:
            raise CodexLauncherError("explicit provider consent is required")
        launcher = self.resolver.resolve()
        if launcher.kind not in {"CMD", "EXE"}:
            raise CodexLauncherError(f"unsupported launcher kind: {launcher.kind}")
        output_path = Path(tempfile.mkstemp(prefix="lco-codex-", suffix=".txt")[1])
        command = [launcher.path, "exec", "--ephemeral", "--sandbox", "read-only", "--skip-git-repo-check", "-C", str(self.cwd), "-o", str(output_path), "--", request.prompt_preview]
        started = time.perf_counter()
        try:
            completed = subprocess.run(command, cwd=self.cwd, capture_output=True, text=True, timeout=request.timeout_seconds, check=False)
        except subprocess.TimeoutExpired as exc:
            return AdapterResult(request.request_id, "TIMEOUT", str(exc)[:240], None, True, "no files changed", {"provider": self.provider_id})
        except (OSError, subprocess.SubprocessError) as exc:
            return AdapterResult(request.request_id, "FAILED", str(exc)[:240], None, False, "no files changed", {"provider": self.provider_id})
        answer = output_path.read_text(encoding="utf-8", errors="replace")[:2000] if output_path.exists() else (completed.stdout or completed.stderr)[:2000]
        return AdapterResult(request.request_id, "COMPLETED" if completed.returncode == 0 else "FAILED", answer, completed.returncode, False, "no files changed", {"provider": self.provider_id, "duration_ms": str(round((time.perf_counter() - started) * 1000, 2))})


class CodexDryRunAdapter(OfficialClientAdapter):
    provider_id = "codex-cli"

    def preflight(self) -> ProviderCapabilityRecord:
        return ProviderCapabilityRecord(self.provider_id, CapabilityTier.CLIENT_STANDARD, ("coding", "verification"), False, None)

    def preview(self, request: AdapterRequest) -> AdapterRequest:
        return request.validate()

    def execute_dry_run(self, request: AdapterRequest) -> AdapterResult:
        request.validate()
        return AdapterResult(request.request_id, "DRY_RUN", request.prompt_preview[:240], None, False, "no files changed", {"provider": self.provider_id, "consent": str(request.consent_required)})
