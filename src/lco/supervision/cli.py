"""Safe discovery and command construction for the installed Codex CLI."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class CodexDiscoveryError(RuntimeError):
    """Codex cannot be used by the supervisor."""


@dataclass(frozen=True)
class CodexCliInfo:
    path: str
    version: str
    status: str
    noninteractive: bool
    json_events: bool
    resume_supported: bool
    reason: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "version": self.version,
            "status": self.status,
            "noninteractive": self.noninteractive,
            "json_events": self.json_events,
            "resume_supported": self.resume_supported,
            "reason": self.reason,
        }


class CodexCliResolver:
    """Find a user-installed launcher without using the WindowsApps alias."""

    def __init__(self, executable: str | Path | None = None) -> None:
        self.executable = str(executable) if executable is not None else None

    def resolve_path(self) -> str:
        candidates: list[str] = []
        if self.executable:
            candidates.append(self.executable)
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidates.extend((str(Path(appdata) / "npm" / "codex.cmd"), str(Path(appdata) / "npm" / "codex.exe")))
        found = shutil.which("codex")
        if found:
            candidates.append(found)
        for item in candidates:
            path = Path(item)
            if not path.exists():
                continue
            if path.parent.name.casefold() == "windowsapps":
                continue
            if path.is_file():
                return str(path.resolve())
        raise CodexDiscoveryError("Codex CLI non trovato in un launcher eseguibile")

    @staticmethod
    def _run(path: str, args: tuple[str, ...], timeout: float = 10.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run([path, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False)

    def discover(self) -> CodexCliInfo:
        try:
            path = self.resolve_path()
            version_result = self._run(path, ("--version",))
            version_output = (version_result.stdout or version_result.stderr).strip()
            version_match = re.search(r"(?:codex-cli\s+)?([0-9]+\.[0-9]+\.[0-9]+(?:[-+][^\s]+)?)", version_output)
            version = version_match.group(1) if version_match else version_output[:80]
            help_result = self._run(path, ("exec", "--help"))
            help_text = f"{help_result.stdout}\n{help_result.stderr}"
            resume_result = self._run(path, ("exec", "resume", "--help"))
            resume_text = f"{resume_result.stdout}\n{resume_result.stderr}"
            noninteractive = help_result.returncode == 0 and "Run Codex non-interactively" in help_text
            json_events = "--json" in help_text
            resume_supported = resume_result.returncode == 0 and "Resume a previous session" in resume_text
            status = "READY" if version_result.returncode == 0 and noninteractive and json_events else "WARNING"
            reason = "" if status == "READY" else "Codex trovato ma alcune capability non sono state verificate"
            return CodexCliInfo(str(path), version or "unknown", status, noninteractive, json_events, resume_supported, reason)
        except (CodexDiscoveryError, OSError, subprocess.SubprocessError) as exc:
            return CodexCliInfo("", "", "ERROR", False, False, False, str(exc))


class CodexCommandBuilder:
    """Build argv arrays only; no shell interpolation is ever used."""

    def __init__(self, info: CodexCliInfo, *, sandbox: str = "workspace-write", model: str | None = None) -> None:
        if sandbox not in {"read-only", "workspace-write"}:
            raise ValueError("supervisor sandbox must be read-only or workspace-write")
        if info.status == "ERROR" or not info.path:
            raise CodexDiscoveryError("Codex CLI non disponibile")
        self.info = info
        self.sandbox = sandbox
        self.model = model

    @staticmethod
    def _validated_workspace(workspace: str | Path) -> str:
        path = Path(workspace).expanduser().resolve()
        if not path.is_dir():
            raise ValueError(f"workspace non valido: {path}")
        return str(path)

    def build(
        self,
        workspace: str | Path,
        output_file: str | Path,
        *,
        resume_session_id: str | None = None,
        persist_session: bool = False,
    ) -> tuple[str, ...]:
        workdir = self._validated_workspace(workspace)
        output = Path(output_file).expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        if resume_session_id is not None and not self.info.resume_supported:
            raise CodexDiscoveryError("resume non supportato dal Codex CLI rilevato")
        if resume_session_id:
            args: list[str] = [self.info.path, "exec", "resume", resume_session_id, "--json", "--skip-git-repo-check", "-o", str(output), "-"]
        else:
            args = [self.info.path, "exec", "--json", "--skip-git-repo-check"]
            if not persist_session:
                args.append("--ephemeral")
            args.extend(["--sandbox", self.sandbox, "-C", workdir, "-o", str(output), "-"])
        if self.model:
            index = 4 if resume_session_id else 2
            args[index:index] = ["--model", self.model]
        return tuple(args)
