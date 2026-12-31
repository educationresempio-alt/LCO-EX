"""Coding provider abstraction with a safe Qwen Code subprocess adapter."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.request import Request, urlopen

from lco.ai.provider import OllamaProvider


@dataclass(frozen=True)
class CodingResult:
    provider: str
    phase: str
    success: bool
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: float
    modified_files: tuple[str, ...] = ()
    error: str = ""
    transient_files: tuple[str, ...] = ()
    edit_strategy: str = ""


class CodingProvider(Protocol):
    def availability(self) -> dict[str, object]: ...
    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze") -> CodingResult: ...
    def cancel(self) -> None: ...


class QwenCodeProvider:
    """Invokes the official user launcher only; never reads auth files."""

    def __init__(self, executable: str | Path | None = None, *, endpoint: str | None = None, model: str | None = None, approval_mode: str = "auto-edit") -> None:
        self.executable = str(executable or shutil.which("qwen.cmd") or shutil.which("qwen") or "qwen.cmd")
        self.endpoint = endpoint or os.getenv("LCO_OLLAMA_ENDPOINT", "")
        self.model = model or os.getenv("LCO_QWEN_CODE_MODEL", "")
        self.approval_mode = approval_mode
        if not self.endpoint or not self.model:
            try:
                from lco.ai.provider import OllamaProviderConfig

                config = OllamaProviderConfig.from_env()
                self.endpoint = self.endpoint or config.endpoint
            except (OSError, ValueError):
                pass
        if self.endpoint and not self.model:
            self.model = self._discover_coding_model(self.endpoint)
        self._process: subprocess.Popen[str] | None = None

    @staticmethod
    def _discover_coding_model(endpoint: str) -> str:
        try:
            request = Request(endpoint.rstrip("/") + "/api/tags", method="GET")
            with urlopen(request, timeout=5) as response:
                payload = json.loads(response.read().decode("utf-8"))
            entries = [item for item in payload.get("models", []) if isinstance(item, dict)]
            coding = [item for item in entries if "qwen" in str(item.get("name", "")).casefold() and "coder" in str(item.get("name", "")).casefold()]
            if not coding:
                return ""
            return str(max(coding, key=lambda item: int(item.get("size", 0) or 0)).get("name", ""))
        except (OSError, ValueError, json.JSONDecodeError):
            return ""

    def availability(self) -> dict[str, object]:
        path = Path(self.executable) if Path(self.executable).is_file() else None
        try:
            result = subprocess.run([self.executable, "--version"], capture_output=True, text=True, timeout=10, check=False)
            return {"available": result.returncode == 0, "path": str(path or self.executable), "version": result.stdout.strip(), "stderr": result.stderr.strip(), "exit_code": result.returncode, "endpoint": self.endpoint, "model": self.model, "model_configured": bool(self.model)}
        except (OSError, subprocess.SubprocessError) as exc:
            return {"available": False, "path": str(path or self.executable), "error": str(exc)}

    @staticmethod
    def _workspace_files(workspace: Path) -> tuple[set[str], tuple[str, ...]]:
        files: set[str] = set()
        violations: list[str] = []
        for path in workspace.rglob("*"):
            try:
                resolved = path.resolve()
                resolved.relative_to(workspace)
            except (OSError, ValueError):
                violations.append(str(path))
                continue
            if path.is_file():
                files.add(str(path.relative_to(workspace)))
        return files, tuple(sorted(violations))

    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze", safe_mode: bool = False) -> CodingResult:
        workspace = workspace.resolve()
        if not workspace.is_dir():
            raise ValueError("workspace must exist")
        before, before_violations = self._workspace_files(workspace)
        if before_violations:
            return CodingResult("qwen-code", phase, False, None, "", "workspace contains an out-of-scope link", 0.0, before_violations, error="workspace containment violation")
        started = time.perf_counter()
        try:
            if not self.endpoint or not self.model:
                return CodingResult("qwen-code", phase, False, None, "", "Qwen Code endpoint/model is not configured", 0.0, error="missing Ollama coding model configuration")
            command = [
                self.executable,
                "--auth-type", "openai",
                "--model", self.model,
                "--openai-api-key", "ollama-local",
                "--openai-base-url", self.endpoint.rstrip("/") + "/v1",
                "--approval-mode", self.approval_mode,
                "--allowed-tools", "read_file", "edit", "write_file",
                "--prompt", prompt,
                "--output-format", "json",
            ]
            if safe_mode:
                command.append("--safe-mode")
            # The local Ollama OpenAI-compatible endpoint does not authenticate.
            # Qwen Code still requires an envKey for the openai protocol; inject
            # a non-secret process-local placeholder and never persist it.
            allowed_env = {
                key: os.environ.get(key, "")
                for key in ("PATH", "SystemRoot", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOME")
            }
            # Qwen's Windows helpers may derive cache paths from ProgramData.
            # Keep the real drive identity (changing SystemDrive to a directory
            # makes the official Windows path resolver treat `/file.py` as C:\\)
            # and redirect only disposable cache roots into the workspace.
            isolated_tmp = workspace / ".qwen-tmp"
            transient_roots: tuple[Path, ...] = (workspace / "ProgramData", isolated_tmp)
            isolated_tmp.mkdir(exist_ok=True)
            allowed_env["SystemDrive"] = os.environ.get("SystemDrive", "C:")
            allowed_env["ProgramData"] = str(workspace / "ProgramData")
            allowed_env["TEMP"] = str(isolated_tmp)
            allowed_env["TMP"] = str(isolated_tmp)
            allowed_env["LCO_OLLAMA_API_KEY"] = os.environ.get("LCO_OLLAMA_API_KEY", "ollama-local")
            self._process = subprocess.Popen(command, cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=allowed_env, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            stdout, stderr = self._process.communicate(timeout=timeout_seconds)
            code = self._process.returncode
            self._terminate_tree(self._process.pid)
        except subprocess.TimeoutExpired:
            self.cancel()
            return CodingResult("qwen-code", phase, False, None, "", "timeout", (time.perf_counter()-started)*1000, error="timeout")
        except OSError as exc:
            return CodingResult("qwen-code", phase, False, None, "", str(exc), (time.perf_counter()-started)*1000, error=str(exc))
        finally:
            self._process = None
        after, after_violations = self._workspace_files(workspace)
        all_changed = tuple(sorted(before.symmetric_difference(after)))
        transient_names = tuple(
            item for item in all_changed
            if any(item == str(root.relative_to(workspace)) or item.startswith(str(root.relative_to(workspace)) + os.sep) for root in transient_roots)
        )
        changed = tuple(item for item in all_changed if item not in transient_names)
        error = ""
        if code != 0:
            error = stderr.strip() or "qwen exited non-zero"
            try:
                payload = json.loads(stdout)
                if isinstance(payload, list):
                    payload = payload[-1] if payload else {}
                if isinstance(payload, dict):
                    detail = payload.get("error")
                    if isinstance(detail, dict):
                        error = str(detail.get("message") or error)
                    elif detail:
                        error = str(detail)
            except (json.JSONDecodeError, TypeError):
                pass
        if after_violations:
            error = "workspace containment violation"
        mutating_phase = phase.casefold() in {"modify", "fix", "code", "act", "execute"}
        if mutating_phase and not changed and not after_violations:
            # A zero exit code only proves that the CLI terminated. Coding
            # completion requires an observed workspace post-condition.
            error = "no workspace modification observed"
        for root in transient_roots:
            if root.is_dir():
                shutil.rmtree(root, ignore_errors=True)
        return CodingResult("qwen-code", phase, code == 0 and not after_violations and not (mutating_phase and not changed), code, stdout[-200_000:], stderr[-50_000:], (time.perf_counter()-started)*1000, changed + after_violations, error, transient_names)

    def cancel(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._terminate_tree(self._process.pid)

    def structured_edit(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ) -> CodingResult:
        """Apply an Ollama structured ``edit`` tool call as a bounded fallback.

        This is intentionally separate from the Qwen Code subprocess path.  It
        is used only when a caller has an explicit target and exact old/new
        strings; free-form model text is never interpreted as a patch.
        """
        workspace = workspace.resolve()
        target = Path(file_path)
        if not target.is_absolute():
            target = workspace / target
        target = target.resolve()
        started = time.perf_counter()
        try:
            target.relative_to(workspace)
            if not target.is_file():
                raise ValueError("target file does not exist")
            if not old_string or old_string == new_string:
                raise ValueError("invalid structured edit strings")
            current = target.read_text(encoding="utf-8")
            if current.count(old_string) != 1:
                raise ValueError("old_string must match exactly one occurrence")
            if not self.endpoint or not self.model:
                raise ValueError("missing Ollama coding model configuration")
            tool = {
                "type": "function",
                "function": {
                    "name": "edit",
                    "description": "Edit one existing file using an exact replacement.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "file_path": {"type": "string"},
                            "old_string": {"type": "string"},
                            "new_string": {"type": "string"},
                        },
                        "required": ["file_path", "old_string", "new_string"],
                    },
                },
            }
            request_body = {
                "model": self.model,
                "messages": [
                    {
                        "role": "system",
                        "content": "Return exactly one structured edit tool call. Never return a text patch.",
                    },
                    {
                        "role": "user",
                        "content": (
                            prompt or "Apply the supplied exact edit."
                        )
                        + "\nAuthorized target: "
                        + str(target)
                        + "\nAuthorized old_string: "
                        + old_string
                        + "\nAuthorized new_string: "
                        + new_string
                        + "\nReturn exactly these values in one edit tool call.",
                    },
                ],
                "tools": [tool],
                "tool_choice": {"type": "function", "function": {"name": "edit"}},
                "stream": False,
                "temperature": 0,
            }
            request = Request(
                self.endpoint.rstrip("/") + "/v1/chat/completions",
                data=json.dumps(request_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
            message = payload.get("choices", [{}])[0].get("message", {})
            calls = message.get("tool_calls", []) if isinstance(message, dict) else []
            if not isinstance(calls, list) or len(calls) != 1:
                raise ValueError("structured edit tool call missing")
            function = calls[0].get("function", {}) if isinstance(calls[0], dict) else {}
            if function.get("name") != "edit":
                raise ValueError("unexpected structured tool name")
            arguments = function.get("arguments", {})
            if isinstance(arguments, str):
                arguments = json.loads(arguments)
            if not isinstance(arguments, dict):
                raise ValueError("structured edit arguments are invalid")
            returned_path = Path(str(arguments.get("file_path", ""))).resolve()
            returned_old = str(arguments.get("old_string", ""))
            returned_new = str(arguments.get("new_string", ""))
            if returned_path != target or returned_old != old_string or returned_new != new_string:
                raise ValueError("structured edit does not match the authorized request")
            updated = current.replace(old_string, new_string, 1)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent, delete=False
            ) as handle:
                handle.write(updated)
                temporary = Path(handle.name)
            os.replace(temporary, target)
            return CodingResult(
                "qwen-code-structured-edit",
                "modify",
                True,
                0,
                json.dumps({"tool": "edit", "file": str(target.relative_to(workspace))}),
                "",
                (time.perf_counter() - started) * 1000,
                (str(target.relative_to(workspace)),),
                edit_strategy="STRUCTURED_EDIT",
            )
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return CodingResult(
                "qwen-code-structured-edit",
                "modify",
                False,
                1,
                "",
                str(exc),
                (time.perf_counter() - started) * 1000,
                error=str(exc),
                edit_strategy="STRUCTURED_EDIT",
            )

    @staticmethod
    def _terminate_tree(pid: int) -> None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, check=False)
        else:
            try:
                os.kill(pid, 15)
            except OSError:
                pass


@dataclass
class OllamaCodingProvider:
    provider: OllamaProvider

    def availability(self) -> dict[str, object]:
        health = self.provider.probe_health(run_inference=False)
        return health.as_dict()

    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze") -> CodingResult:
        started = time.perf_counter()
        try:
            response = self.provider.generate_structured(prompt)
            mutating_phase = phase.casefold() in {"modify", "fix", "code", "act", "execute"}
            has_response = bool(response.strip())
            error = "" if has_response else "empty response"
            if mutating_phase and has_response:
                error = "Ollama fallback is analysis-only; no workspace modification observed"
            return CodingResult("ollama", phase, has_response and not mutating_phase, 0, response, "", (time.perf_counter()-started)*1000, error=error)
        except Exception as exc:  # provider converts transport failures to its typed error
            return CodingResult("ollama", phase, False, 1, "", str(exc), (time.perf_counter()-started)*1000, error=str(exc))

    def cancel(self) -> None:
        return None


class AutoCodingProvider:
    """Select Qwen Code first and fall back to the bounded Ollama adapter.

    The fallback is intentionally honest: ``OllamaCodingProvider`` can produce
    an analysis/plan but does not mutate a workspace. A caller must therefore
    verify file post-conditions before marking a coding task complete.
    """

    def __init__(self, qwen: QwenCodeProvider | None = None, ollama: OllamaCodingProvider | None = None) -> None:
        self.qwen = qwen or QwenCodeProvider()
        if ollama is None:
            from lco.ai.provider import OllamaProviderConfig

            ollama = OllamaCodingProvider(OllamaProvider(OllamaProviderConfig.from_env()))
        self.ollama = ollama
        self.last_provider = ""

    def availability(self) -> dict[str, object]:
        qwen_status = self.qwen.availability()
        ollama_status = self.ollama.availability()
        qwen_ready = bool(qwen_status.get("available") and qwen_status.get("model_configured"))
        return {
            "available": qwen_ready or bool(ollama_status.get("available")),
            "mode": "AUTO",
            "preferred": "QWEN_CODE",
            "qwen_code": qwen_status,
            "ollama": ollama_status,
            "selected": "QWEN_CODE" if qwen_ready else ("OLLAMA" if ollama_status.get("available") else "NONE"),
        }

    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze") -> CodingResult:
        qwen_status = self.qwen.availability()
        if bool(qwen_status.get("available") and qwen_status.get("model_configured")):
            self.last_provider = "QWEN_CODE"
            result = self.qwen.run(prompt, workspace, timeout_seconds=timeout_seconds, phase=phase)
            if result.success:
                return result
        self.last_provider = "OLLAMA"
        return self.ollama.run(prompt, workspace, timeout_seconds=timeout_seconds, phase=phase)

    def cancel(self) -> None:
        self.qwen.cancel()
        self.ollama.cancel()

    def edit(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        strategy: str = "AUTO",
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ):
        """Run the verified native/structured edit strategy for Qwen Code."""
        from .edit_strategy import CodingEditStrategy, EditStrategy

        selected = EditStrategy(strategy.strip().upper())
        return CodingEditStrategy(self.qwen).apply(
            workspace,
            file_path,
            old_string,
            new_string,
            strategy=selected,
            prompt=prompt,
            timeout_seconds=timeout_seconds,
        )


def create_coding_provider(mode: str = "AUTO") -> CodingProvider:
    """Create the configured modular provider without persisting credentials."""
    normalized = mode.strip().upper()
    if normalized == "QWEN_CODE":
        return QwenCodeProvider()
    if normalized == "OLLAMA":
        from lco.ai.provider import OllamaProviderConfig

        return OllamaCodingProvider(OllamaProvider(OllamaProviderConfig.from_env()))
    if normalized == "AUTO":
        return AutoCodingProvider()
    raise ValueError("unsupported coding provider mode")
