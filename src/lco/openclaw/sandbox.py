"""Restricted process boundary for future non-native skill bindings.

The Phase 2 capabilities remain native LCO code.  This sandbox deliberately
accepts only an internal health-check command so it cannot become an arbitrary
shell launcher.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


class SandboxError(RuntimeError):
    pass


@dataclass(frozen=True)
class SandboxResult:
    status: str
    exit_code: int
    stdout: str
    stderr: str
    cwd: str
    network_enabled: bool = False


class SkillProcessSandbox:
    """Run only a fixed LCO-owned probe in a temporary, minimal environment."""

    def __init__(self, *, timeout_seconds: float = 5.0, max_output: int = 4_000) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_output = max_output

    def health_check(self, allowed_root: Path) -> SandboxResult:
        root = allowed_root.expanduser().resolve()
        if not root.is_dir():
            raise SandboxError("the allowed root must exist")
        with tempfile.TemporaryDirectory(prefix="lco-openclaw-sandbox-") as raw:
            cwd = Path(raw).resolve()
            environment = {
                "PYTHONIOENCODING": "utf-8",
                "PYTHONNOUSERSITE": "1",
                "LCO_SANDBOX_ALLOWED_ROOT": str(root),
                "LCO_SANDBOX_NETWORK": "deny",
                "PATH": os.environ.get("SystemRoot", r"C:\Windows") + r"\System32",
            }
            try:
                completed = subprocess.run(
                    [sys.executable, "-c", "print('lco-sandbox-ready')"],
                    cwd=cwd,
                    env=environment,
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_seconds,
                    check=False,
                )
            except subprocess.TimeoutExpired as exc:
                raise SandboxError("sandbox health check timed out") from exc
        stdout = completed.stdout[: self.max_output]
        stderr = completed.stderr[: self.max_output]
        return SandboxResult(
            "PASS" if completed.returncode == 0 and stdout.strip() == "lco-sandbox-ready" else "FAILED",
            completed.returncode,
            stdout,
            stderr,
            str(cwd),
        )
