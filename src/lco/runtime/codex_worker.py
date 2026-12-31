from __future__ import annotations
import subprocess
import time
import hashlib
from dataclasses import dataclass
from pathlib import Path
from lco.orchestration.codex import CodexCliAdapter


@dataclass(frozen=True)
class CodexDelegationSession:
    session_id: str
    problem_id: str
    prompt_preview: str


@dataclass(frozen=True)
class DelegationResult:
    status: str
    exit_code: int | None
    stdout: str
    stderr: str
    duration_ms: float
    files_changed: tuple[str, ...] = ()


class CodexProcessWorker:
    def __init__(self, root: Path, adapter: CodexCliAdapter | None = None):
        self.root, self.adapter = root, adapter or CodexCliAdapter(cwd=root)

    def run(
        self,
        session: CodexDelegationSession,
        prompt: str,
        timeout: float,
        write: bool = False,
    ) -> DelegationResult:
        if not write:
            prompt = prompt + "\nDo not modify files; return a proposal only."
        before = self._manifest()
        started = time.perf_counter()
        command = [
            self.adapter.resolver.resolve().path,
            "exec",
            "--ephemeral",
            "--sandbox",
            ("workspace-write" if write else "read-only"),
            "--skip-git-repo-check",
            "-C",
            str(self.root),
            "--",
            prompt,
        ]
        try:
            result = subprocess.run(
                command,
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
            after = self._manifest()
            changed = tuple(sorted(set(before) | set(after)))
            changed = tuple(
                path for path in changed if before.get(path) != after.get(path)
            )
            return DelegationResult(
                "COMPLETED" if result.returncode == 0 else "FAILED",
                result.returncode,
                result.stdout[:10000],
                (result.stderr or "")[:2000],
                round((time.perf_counter() - started) * 1000, 2),
                changed,
            )
        except subprocess.TimeoutExpired as exc:
            return DelegationResult(
                "TIMEOUT",
                None,
                str(exc),
                "",
                round((time.perf_counter() - started) * 1000, 2),
            )

    def _manifest(self) -> dict[str, str]:
        excluded = {".git", ".lco-state", "__pycache__", ".pytest_cache"}
        return {
            path.relative_to(self.root).as_posix(): hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
            for path in self.root.rglob("*")
            if path.is_file() and not any(part in excluded for part in path.parts)
        }
