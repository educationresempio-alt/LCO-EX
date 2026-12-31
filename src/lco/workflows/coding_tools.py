"""Governed coding handlers used by the product workflow engine.

The handlers bridge the existing coding provider into ``WorkflowEngine``
without parsing prose or Markdown as a patch.  Exact edits use the certified
``CodingEditStrategy``; test execution is owned by LCO and never delegated to
an unrestricted model shell.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Protocol

from lco.coding import CodingEditStrategy, EditStrategy
from lco.coding.provider import CodingResult

from .models import StepResult, WorkflowRun, WorkflowStep


class CodingWorkflowProvider(Protocol):
    def run(
        self,
        prompt: str,
        workspace: Path,
        *,
        timeout_seconds: float = 120.0,
        phase: str = "analyze",
    ) -> CodingResult: ...

    def structured_edit(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ) -> CodingResult: ...


class GovernedCodingWorkflowTools:
    """Exact-edit and pytest handlers confined to one product workspace."""

    def __init__(
        self,
        workspace: str | Path,
        provider_factory: Callable[[], CodingWorkflowProvider],
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.provider_factory = provider_factory

    def _workspace(self, value: object) -> Path:
        candidate = Path(str(value or self.workspace))
        target = (
            self.workspace / candidate if not candidate.is_absolute() else candidate
        ).resolve()
        if target != self.workspace and self.workspace not in target.parents:
            raise ValueError("coding workspace outside configured workspace")
        if not target.is_dir():
            raise ValueError("coding workspace does not exist")
        return target

    @staticmethod
    def _existing_artifacts(workspace: Path, paths: tuple[str, ...]) -> tuple[str, ...]:
        artifacts: list[str] = []
        for item in paths:
            candidate = Path(item)
            target = (
                workspace / candidate if not candidate.is_absolute() else candidate
            ).resolve()
            try:
                target.relative_to(workspace)
            except ValueError:
                continue
            if target.is_file():
                artifacts.append(str(target))
        return tuple(sorted(set(artifacts)))

    def structured_edit(
        self,
        _step: WorkflowStep,
        _run: WorkflowRun,
        values: dict[str, Any],
    ) -> StepResult:
        workspace = self._workspace(values.get("workspace"))
        provider = self.provider_factory()
        timeout = max(1.0, float(values.get("timeout_seconds", 180.0)))
        objective = str(values.get("objective", "")).strip()
        file_path = str(values.get("file_path") or values.get("path") or "").strip()
        old_string = str(values.get("old_string", ""))
        new_string = str(values.get("new_string", ""))

        if file_path and old_string and old_string != new_string:
            outcome = CodingEditStrategy(provider).apply(
                workspace,
                file_path,
                old_string,
                new_string,
                strategy=EditStrategy.AUTO,
                prompt=objective,
                timeout_seconds=timeout,
            )
            if not outcome.success:
                raise RuntimeError(outcome.result.error or "modifica strutturata non verificata")
            artifacts = self._existing_artifacts(
                workspace,
                outcome.result.modified_files or (file_path,),
            )
            return StepResult(
                {
                    "provider": outcome.result.provider,
                    "edit_strategy": outcome.strategy.value,
                    "modified_files": list(outcome.result.modified_files or (file_path,)),
                    "before_sha256": outcome.before_sha256,
                    "after_sha256": outcome.after_sha256,
                    "verified": outcome.verified,
                },
                artifacts,
                verified=outcome.verified,
                metadata={"governed": True, "workspace_confined": True},
            )

        if not objective:
            raise ValueError(
                "coding workflow requires objective or exact file_path/old_string/new_string"
            )
        result = provider.run(
            objective,
            workspace,
            timeout_seconds=timeout,
            phase="modify",
        )
        if not result.success or not result.modified_files:
            raise RuntimeError(result.error or "nessuna modifica del workspace verificata")
        artifacts = self._existing_artifacts(workspace, result.modified_files)
        return StepResult(
            {
                "provider": result.provider,
                "edit_strategy": result.edit_strategy or "NATIVE_EDIT",
                "modified_files": list(result.modified_files),
                "exit_code": result.exit_code,
                "verified": bool(artifacts),
            },
            artifacts,
            verified=bool(artifacts),
            metadata={"governed": True, "workspace_confined": True},
        )

    def test(
        self,
        _step: WorkflowStep,
        _run: WorkflowRun,
        values: dict[str, Any],
    ) -> StepResult:
        workspace = self._workspace(values.get("workspace"))
        requested = values.get("test_paths", ())
        if isinstance(requested, str):
            requested = (requested,)
        safe_paths: list[str] = []
        if isinstance(requested, (list, tuple)):
            for item in requested:
                candidate = (workspace / str(item)).resolve()
                try:
                    relative = candidate.relative_to(workspace)
                except ValueError as exc:
                    raise ValueError("test path outside coding workspace") from exc
                safe_paths.append(str(relative))
        command = [sys.executable, "-m", "pytest", "-q", *safe_paths]
        timeout = max(1.0, float(values.get("test_timeout_seconds", 180.0)))
        try:
            completed = subprocess.run(
                command,
                cwd=workspace,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("test coding scaduto") from exc
        output = {
            "command": [sys.executable, "-m", "pytest", "-q", *safe_paths],
            "exit_code": completed.returncode,
            "stdout": completed.stdout[-50_000:],
            "stderr": completed.stderr[-20_000:],
            "passed": completed.returncode == 0,
        }
        if completed.returncode != 0:
            raise RuntimeError(
                (completed.stderr or completed.stdout or "test coding non superato")[-2_000:]
            )
        return StepResult(
            output,
            verified=True,
            metadata={"governed": True, "shell": False},
        )


__all__ = ["CodingWorkflowProvider", "GovernedCodingWorkflowTools"]
