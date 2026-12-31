"""Atomic transition state, append-only audit and explicit rollback coordination."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .engine import TransitionError, TransitionResult


class RollbackError(TransitionError):
    """Base rollback-domain error."""


class CompensationMissingError(RollbackError):
    """Raised when no explicit compensation has been registered."""


class RollbackState(StrEnum):
    ROLLBACK_REQUIRED = "ROLLBACK_REQUIRED"
    ROLLED_BACK = "ROLLED_BACK"
    ROLLBACK_FAILED = "ROLLBACK_FAILED"


@dataclass(frozen=True)
class TransitionSnapshot:
    transition_id: str
    state: str
    reason: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checksum: str = ""

    def with_checksum(self) -> "TransitionSnapshot":
        payload = {"transition_id": self.transition_id, "state": self.state, "reason": self.reason, "created_at": self.created_at}
        return TransitionSnapshot(**{**self.__dict__, "checksum": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()})


@dataclass(frozen=True)
class RollbackRequest:
    transition_id: str
    approval_id: str
    reason: str
    rollback_id: str = field(default_factory=lambda: str(uuid4()))


@dataclass(frozen=True)
class RollbackDecision:
    rollback_id: str
    transition_id: str
    approval_id: str
    allowed: bool
    reason: str
    decided_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass(frozen=True)
class RollbackResult:
    rollback_id: str
    transition_id: str
    state: RollbackState
    reason: str
    decided_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checksum: str = ""

    def with_checksum(self) -> "RollbackResult":
        payload = {"rollback_id": self.rollback_id, "transition_id": self.transition_id, "state": self.state.value, "reason": self.reason, "decided_at": self.decided_at}
        return RollbackResult(**{**self.__dict__, "checksum": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()})


class TransitionStateStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def snapshot(self, result: TransitionResult) -> TransitionSnapshot:
        item = TransitionSnapshot(result.transition_id, result.state.value, result.reason).with_checksum()
        self._write(self.root / f"{result.transition_id}.snapshot.json", item.__dict__)
        return item

    def save_rollback(self, result: RollbackResult) -> None:
        self._write(self.root / f"{result.rollback_id}.rollback.json", {**result.__dict__, "state": result.state.value})

    def load_rollback(self, rollback_id: str) -> RollbackResult:
        try:
            data = json.loads((self.root / f"{rollback_id}.rollback.json").read_text(encoding="utf-8"))
            return RollbackResult(data["rollback_id"], data["transition_id"], RollbackState(data["state"]), data["reason"], data["decided_at"], data["checksum"])
        except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
            raise RollbackError("rollback state unavailable") from exc

    @staticmethod
    def _write(path: Path, payload: dict[str, object]) -> None:
        fd, temporary = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


class TransitionAuditTrail:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, transition_id: str, event: str, detail: str, *, approval_id: str = "", rollback_id: str = "") -> dict[str, str]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        item = {"transition_id": transition_id, "event": event, "detail": detail[:240], "approval_id": approval_id, "rollback_id": rollback_id, "timestamp": datetime.now(timezone.utc).isoformat()}
        item["checksum"] = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
        records = self.records() + [item]
        TransitionStateStore._write(self.path, {"schema": "lco.transition-audit.v1", "records": records})
        return item

    def records(self) -> list[dict[str, str]]:
        if not self.path.exists():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema") != "lco.transition-audit.v1":
            raise RollbackError("audit schema invalid")
        return list(payload.get("records", []))


class RollbackCoordinator:
    def __init__(self, store: TransitionStateStore, audit: TransitionAuditTrail) -> None:
        self.store = store
        self.audit = audit
        self._handlers: dict[str, Callable[[], None]] = {}
        self._results: dict[str, RollbackResult] = {}

    def register_compensation(self, transition_id: str, handler: Callable[[], None]) -> None:
        self._handlers[transition_id] = handler

    def request(self, transition_id: str, approval_id: str, reason: str) -> RollbackRequest:
        if not reason.strip():
            raise RollbackError("rollback reason is required")
        request = RollbackRequest(transition_id, approval_id, reason)
        self.audit.append(transition_id, RollbackState.ROLLBACK_REQUIRED.value, reason, approval_id=approval_id, rollback_id=request.rollback_id)
        return request

    def execute(self, request: RollbackRequest, *, authorized: bool = False) -> RollbackResult:
        if request.rollback_id in self._results:
            return self._results[request.rollback_id]
        if not authorized:
            raise RollbackError("explicit rollback authorization is required")
        handler = self._handlers.get(request.transition_id)
        if handler is None:
            raise CompensationMissingError("explicit compensation is not registered")
        try:
            handler()
            result = RollbackResult(request.rollback_id, request.transition_id, RollbackState.ROLLED_BACK, "compensation completed").with_checksum()
        except Exception as exc:
            result = RollbackResult(request.rollback_id, request.transition_id, RollbackState.ROLLBACK_FAILED, str(exc)).with_checksum()
        self._results[request.rollback_id] = result
        self.store.save_rollback(result)
        self.audit.append(request.transition_id, result.state.value, result.reason, approval_id=request.approval_id, rollback_id=request.rollback_id)
        return result
