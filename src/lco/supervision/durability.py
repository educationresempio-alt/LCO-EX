"""Crash-safe state and append-only journal primitives for supervision.

The store is deliberately small and dependency-free.  State is written to a
unique temporary file, replaced atomically, and accompanied by a SHA-256
checksum.  Every successful save also appends the complete state to a journal;
that gives startup recovery a trustworthy previous point when Windows or a
process crash leaves the main JSON truncated.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from .models import utc_now


@dataclass(frozen=True)
class RecoveryResult:
    payload: dict[str, Any] | None
    recovered: bool
    reason: str = ""


class AtomicStateStore:
    """Persist JSON state, checksums and journal records without ambiguity."""

    def __init__(self, path: str | Path, *, journal_path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.checksum_path = self.path.with_suffix(self.path.suffix + ".sha256")
        self.journal_path = Path(journal_path).expanduser().resolve() if journal_path else self.path.with_suffix(".journal.jsonl")
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _encoded(payload: dict[str, Any]) -> bytes:
        return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    @staticmethod
    def _digest(encoded: bytes) -> str:
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _replace(source: Path, target: Path) -> None:
        last_error: PermissionError | None = None
        for attempt in range(7):
            try:
                source.replace(target)
                return
            except PermissionError as exc:
                last_error = exc
                time.sleep(0.03 * (2**attempt))
        if last_error is not None:
            raise last_error

    def _append(self, record: dict[str, Any]) -> None:
        with self.journal_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def save(self, payload: dict[str, Any], *, event: str = "STATE_SAVED") -> str:
        encoded = self._encoded(payload)
        digest = self._digest(encoded)
        temporary = self.path.with_name(f"{self.path.stem}.{uuid4().hex}.tmp")
        checksum_tmp = self.checksum_path.with_name(f"{self.checksum_path.stem}.{uuid4().hex}.tmp")
        try:
            temporary.write_bytes(encoded)
            checksum_tmp.write_text(digest + "\n", encoding="ascii")
            self._replace(temporary, self.path)
            self._replace(checksum_tmp, self.checksum_path)
            self._append({"timestamp": utc_now(), "event": event, "sha256": digest, "state": payload})
            return digest
        finally:
            temporary.unlink(missing_ok=True)
            checksum_tmp.unlink(missing_ok=True)

    def append_event(self, event: str, details: dict[str, Any] | None = None, *, state: dict[str, Any] | None = None) -> None:
        record: dict[str, Any] = {"timestamp": utc_now(), "event": event}
        if details:
            record["details"] = details
        if state is not None:
            encoded = self._encoded(state)
            record["sha256"] = self._digest(encoded)
            record["state"] = state
        self._append(record)

    def load(self) -> dict[str, Any] | None:
        if not self.path.is_file() or not self.checksum_path.is_file():
            return None
        try:
            encoded = self.path.read_bytes()
            expected = self.checksum_path.read_text(encoding="ascii").strip()
            if self._digest(encoded) != expected:
                return None
            payload = json.loads(encoded.decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None

    def recover(self) -> RecoveryResult:
        valid = self.load()
        if valid is not None:
            return RecoveryResult(valid, False)
        if not self.journal_path.is_file():
            return RecoveryResult(None, False, "state e journal non disponibili")
        try:
            lines = self.journal_path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            return RecoveryResult(None, False, f"journal non leggibile: {exc}")
        for line in reversed(lines):
            try:
                record = json.loads(line)
                state = record.get("state") if isinstance(record, dict) else None
                digest = record.get("sha256") if isinstance(record, dict) else None
                if not isinstance(state, dict) or not isinstance(digest, str):
                    continue
                if self._digest(self._encoded(state)) != digest:
                    continue
                try:
                    self.save(state, event="STATE_RECOVERED")
                except OSError:
                    # Returning the validated payload is still safer than
                    # proceeding with a corrupt or empty state.
                    pass
                return RecoveryResult(state, True, "stato ripristinato dall'ultimo record valido")
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        return RecoveryResult(None, False, "nessun record valido nel journal")

    def journal_size(self) -> int:
        try:
            return self.journal_path.stat().st_size
        except OSError:
            return 0
