"""Verified edit strategies for governed coding tasks.

The strategy layer keeps the upstream Qwen Code edit tool as the first choice,
but never treats a textual answer as a patch.  ``AUTO`` accepts native edits
only after checking the exact filesystem post-condition and then falls back to
the structured Ollama edit adapter.
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from .provider import CodingResult


class EditStrategy(StrEnum):
    AUTO = "AUTO"
    NATIVE_EDIT = "NATIVE_EDIT"
    STRUCTURED_EDIT = "STRUCTURED_EDIT"


class EditProvider(Protocol):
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


@dataclass(frozen=True)
class EditOutcome:
    strategy: EditStrategy
    result: CodingResult
    before_sha256: str
    after_sha256: str
    verified: bool

    @property
    def success(self) -> bool:
        return self.verified and self.result.success


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class CodingEditStrategy:
    """Apply one exact edit and verify its post-condition.

    ``NATIVE_EDIT`` is deliberately not silently converted to a fallback;
    callers selecting it get a failed result when the upstream tool does not
    perform the requested edit.  ``AUTO`` is the production strategy.
    """

    def __init__(self, provider: EditProvider) -> None:
        self.provider = provider

    def apply(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        strategy: EditStrategy = EditStrategy.AUTO,
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ) -> EditOutcome:
        root = workspace.resolve()
        target = Path(file_path)
        if not target.is_absolute():
            target = root / target
        target = target.resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return self._failure(
                strategy,
                "target outside workspace",
                target,
                None,
            )
        if not target.is_file():
            return self._failure(strategy, "target file does not exist", target, None)
        if not old_string or old_string == new_string:
            return self._failure(strategy, "invalid structured edit strings", target, None)
        current = target.read_text(encoding="utf-8")
        if current.count(old_string) != 1:
            return self._failure(strategy, "old_string must match exactly one occurrence", target, current)
        before_hash = _sha256(target)
        expected = current.replace(old_string, new_string, 1)

        if strategy in {EditStrategy.AUTO, EditStrategy.NATIVE_EDIT}:
            native = self._native_edit(
                root,
                target,
                old_string,
                new_string,
                prompt=prompt,
                timeout_seconds=timeout_seconds,
            )
            native = replace(native, edit_strategy="NATIVE_EDIT")
            if self._matches(target, expected):
                return EditOutcome(EditStrategy.NATIVE_EDIT, native, before_hash, _sha256(target), True)
            self._restore_target(target, current)
            if strategy is EditStrategy.NATIVE_EDIT:
                return EditOutcome(EditStrategy.NATIVE_EDIT, native, before_hash, _sha256(target), False)

        if strategy is EditStrategy.STRUCTURED_EDIT or strategy is EditStrategy.AUTO:
            structured = self.provider.structured_edit(
                root,
                target,
                old_string,
                new_string,
                prompt=prompt,
                timeout_seconds=timeout_seconds,
            )
            verified = structured.success and self._matches(target, expected)
            after_hash = _sha256(target) if target.is_file() else ""
            return EditOutcome(EditStrategy.STRUCTURED_EDIT, structured, before_hash, after_hash, verified)

        return self._failure(strategy, "unsupported edit strategy", target, current)

    def _native_edit(
        self,
        workspace: Path,
        target: Path,
        old_string: str,
        new_string: str,
        *,
        prompt: str,
        timeout_seconds: float,
    ) -> CodingResult:
        native_prompt = (
            prompt or "Edit the authorized existing file."
        ) + (
            "\nUse only the registered edit tool. Do not return a text patch."
            f"\nAuthorized path: {target}\nExact old_string: {old_string}"
            f"\nExact new_string: {new_string}"
        )
        return self.provider.run(
            native_prompt,
            workspace,
            timeout_seconds=timeout_seconds,
            phase="modify",
        )

    @staticmethod
    def _matches(target: Path, expected: str) -> bool:
        try:
            return target.read_text(encoding="utf-8") == expected
        except (OSError, UnicodeDecodeError):
            return False

    @staticmethod
    def _restore_target(target: Path, content: str) -> None:
        temporary = target.with_suffix(target.suffix + ".lco-restore.tmp")
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, target)

    @staticmethod
    def _failure(
        strategy: EditStrategy,
        message: str,
        target: Path,
        current: str | None,
    ) -> EditOutcome:
        before = hashlib.sha256(current.encode("utf-8")).hexdigest() if current is not None else ""
        result = CodingResult(
            "coding-edit-strategy",
            "modify",
            False,
            1,
            "",
            message,
            0.0,
            error=message,
            edit_strategy=strategy.value,
        )
        return EditOutcome(strategy, result, before, before, False)
