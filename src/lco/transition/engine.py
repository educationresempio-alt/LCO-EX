"""Typed and persistent transition draft engine; it never executes actions."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Mapping, Protocol, Sequence
from uuid import uuid4


class TransitionError(Exception):
    """Base transition-domain error."""


class TransitionValidationError(TransitionError):
    """Raised when a request or context is invalid."""


class TransitionState(StrEnum):
    DRAFT = "DRAFT"
    EVALUATED = "EVALUATED"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"


class TransitionEvent(StrEnum):
    STARTED = "TransitionStarted"
    CONTEXT_VALIDATED = "ContextValidated"
    EVALUATED = "ProposalEvaluated"
    DRAFT_CREATED = "TransitionDraftCreated"
    PERSISTED = "TransitionPersisted"
    BLOCKED = "TransitionBlocked"


@dataclass(frozen=True)
class TransitionRequest:
    objective: str
    source_chapter: str = "9.9"
    target_chapter: str = "10"
    request_id: str = field(default_factory=lambda: str(uuid4()))

    def validate(self) -> "TransitionRequest":
        if not self.objective.strip() or not self.source_chapter.strip() or not self.target_chapter.strip():
            raise TransitionValidationError("objective and chapter identifiers are required")
        return self


@dataclass(frozen=True)
class TransitionContext:
    evidence: tuple[str, ...] = ()
    policy_version: str = "lco.actions.v1"
    baseline_id: str = ""
    readiness_score: float = 0.0
    metadata: Mapping[str, str] = field(default_factory=dict)

    def validate(self) -> "TransitionContext":
        if not 0 <= self.readiness_score <= 1:
            raise TransitionValidationError("readiness score must be between 0 and 1")
        if any(not item.strip() for item in self.evidence):
            raise TransitionValidationError("evidence identifiers must be non-empty")
        return self


@dataclass(frozen=True)
class TransitionResult:
    transition_id: str
    request_id: str
    state: TransitionState
    reason: str
    evidence: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    trace: tuple[str, ...] = ()
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checksum: str = ""

    def payload(self) -> dict[str, object]:
        return {"transition_id": self.transition_id, "request_id": self.request_id, "state": self.state.value, "reason": self.reason, "evidence": self.evidence, "events": self.events, "trace": self.trace, "created_at": self.created_at}

    def with_checksum(self) -> "TransitionResult":
        encoded = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return TransitionResult(**{**self.__dict__, "checksum": hashlib.sha256(encoded.encode()).hexdigest()})


class TransitionValidator(Protocol):
    def validate(self, request: TransitionRequest, context: TransitionContext) -> Sequence[str]: ...


class TransitionEvaluator(Protocol):
    def evaluate(self, request: TransitionRequest, context: TransitionContext) -> str: ...


class _DefaultValidator:
    def validate(self, request: TransitionRequest, context: TransitionContext) -> Sequence[str]:
        request.validate()
        context.validate()
        return ("request-valid", "context-valid")


class _DefaultEvaluator:
    def evaluate(self, _request: TransitionRequest, context: TransitionContext) -> str:
        return "evidence-present" if context.evidence and context.readiness_score >= 0 else "evidence-missing"


class TransitionEngine:
    def __init__(self, state_path: Path | None = None, validator: TransitionValidator | None = None, evaluator: TransitionEvaluator | None = None) -> None:
        self.state_path = state_path
        self.validator = validator or _DefaultValidator()
        self.evaluator = evaluator or _DefaultEvaluator()
        self.metrics = {"transitions": 0, "drafts": 0, "blocked": 0, "validation_errors": 0}
        self.events: list[TransitionEvent] = []

    def create(self, request: TransitionRequest, context: TransitionContext) -> TransitionResult:
        self.metrics["transitions"] += 1
        self.events.append(TransitionEvent.STARTED)
        try:
            trace = tuple(self.validator.validate(request, context))
            self.events.append(TransitionEvent.CONTEXT_VALIDATED)
            evaluation = self.evaluator.evaluate(request, context)
            if not context.evidence:
                self.metrics["blocked"] += 1
                self.events.append(TransitionEvent.BLOCKED)
                result = TransitionResult(str(uuid4()), request.request_id, TransitionState.BLOCKED, "evidence is insufficient", context.evidence, tuple(event.value for event in self.events), trace + (evaluation,))
            else:
                self.events.append(TransitionEvent.EVALUATED)
                self.metrics["drafts"] += 1
                self.events.append(TransitionEvent.DRAFT_CREATED)
                result = TransitionResult(str(uuid4()), request.request_id, TransitionState.DRAFT, "draft created; approval required", context.evidence, tuple(event.value for event in self.events), trace + (evaluation,))
            result = result.with_checksum()
            self._persist(result)
            return result
        except TransitionValidationError:
            self.metrics["validation_errors"] += 1
            raise

    def load(self, transition_id: str) -> TransitionResult:
        if self.state_path is None:
            raise TransitionError("transition persistence is not configured")
        path = self.state_path / f"{transition_id}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return TransitionResult(transition_id=data["transition_id"], request_id=data["request_id"], state=TransitionState(data["state"]), reason=data["reason"], evidence=tuple(data["evidence"]), events=tuple(data["events"]), trace=tuple(data["trace"]), created_at=data["created_at"], checksum=data["checksum"])
        except (OSError, KeyError, json.JSONDecodeError, ValueError) as exc:
            raise TransitionError("transition state is unavailable or corrupt") from exc

    def _persist(self, result: TransitionResult) -> None:
        if self.state_path is None:
            return
        self.state_path.mkdir(parents=True, exist_ok=True)
        target = self.state_path / f"{result.transition_id}.json"
        fd, temporary = tempfile.mkstemp(dir=self.state_path, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(result.payload() | {"checksum": result.checksum}, handle, sort_keys=True, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        except OSError as exc:
            try:
                os.unlink(temporary)
            except OSError:
                temporary = ""
            raise TransitionError("unable to persist transition") from exc
