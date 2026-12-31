"""Approval-only governance for transition drafts."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from pathlib import Path
from uuid import uuid4

from lco.ai.policy import RiskLevel

from .engine import TransitionError, TransitionResult, TransitionState


class ApprovalError(TransitionError):
    """Base approval-domain error."""


class ApprovalDeniedError(ApprovalError):
    """Raised when a decision is not authorized or valid."""


class ApprovalState(StrEnum):
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class ApprovalRequest:
    transition_id: str
    risk: RiskLevel = RiskLevel.MEDIUM
    authorized_deciders: tuple[str, ...] = ()
    required_approvals: int = 1
    expires_at: str = ""
    request_id: str = field(default_factory=lambda: str(uuid4()))

    def validate(self) -> "ApprovalRequest":
        if not self.transition_id.strip() or self.required_approvals < 1:
            raise ApprovalDeniedError("invalid approval request")
        return self


@dataclass(frozen=True)
class ApprovalDecision:
    request_id: str
    transition_id: str
    decider_id: str
    state: ApprovalState
    reason: str
    decided_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    checksum: str = ""

    def with_checksum(self) -> "ApprovalDecision":
        payload = {"request_id": self.request_id, "transition_id": self.transition_id, "decider_id": self.decider_id, "state": self.state.value, "reason": self.reason, "decided_at": self.decided_at}
        return ApprovalDecision(**{**self.__dict__, "checksum": hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()})


@dataclass(frozen=True)
class ApprovalPolicy:
    authorized_deciders: tuple[str, ...] = ()
    high_risk_approvals: int = 2
    timeout_seconds: int = 3600

    def required(self, risk: RiskLevel) -> int:
        return self.high_risk_approvals if risk is RiskLevel.HIGH else 1


@dataclass(frozen=True)
class ApprovalAuditRecord:
    transition_id: str
    request_id: str
    decider_id: str
    state: str
    reason: str
    timestamp: str
    checksum: str


class ApprovalAuditStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, decision: ApprovalDecision) -> ApprovalAuditRecord:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        record_data = {"transition_id": decision.transition_id, "request_id": decision.request_id, "decider_id": decision.decider_id, "state": decision.state.value, "reason": decision.reason[:240], "timestamp": decision.decided_at}
        record = ApprovalAuditRecord(**record_data, checksum=hashlib.sha256(json.dumps(record_data, sort_keys=True).encode()).hexdigest())
        records = self.records()
        records.append(record)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"schema": "lco.transition-approval.v1", "records": [item.__dict__ for item in records]}, handle, sort_keys=True, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return record

    def records(self) -> list[ApprovalAuditRecord]:
        if not self.path.exists():
            return []
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema") != "lco.transition-approval.v1":
            raise ApprovalError("approval audit schema is invalid")
        return [ApprovalAuditRecord(**item) for item in payload.get("records", [])]


class ApprovalGate:
    def __init__(self, policy: ApprovalPolicy | None = None, audit: ApprovalAuditStore | None = None) -> None:
        self.policy = policy or ApprovalPolicy()
        self.audit = audit
        self._requests: dict[str, ApprovalRequest] = {}
        self._decisions: dict[str, list[ApprovalDecision]] = {}

    def request(self, transition: TransitionResult, *, risk: RiskLevel = RiskLevel.MEDIUM) -> ApprovalRequest:
        if transition.state is not TransitionState.DRAFT:
            raise ApprovalDeniedError("only DRAFT transitions can request approval")
        expiry = (datetime.now(timezone.utc) + timedelta(seconds=self.policy.timeout_seconds)).isoformat()
        item = ApprovalRequest(transition.transition_id, risk, self.policy.authorized_deciders, self.policy.required(risk), expiry).validate()
        self._requests[item.request_id] = item
        return item

    def decide(self, request_id: str, decider_id: str, approved: bool, reason: str) -> ApprovalDecision:
        request = self._requests.get(request_id)
        if request is None:
            raise ApprovalDeniedError("approval request not found")
        if not reason.strip():
            raise ApprovalDeniedError("decision reason is required")
        if request.authorized_deciders and decider_id not in request.authorized_deciders:
            raise ApprovalDeniedError("decider is not authorized")
        if any(item.decider_id == decider_id for item in self._decisions.get(request_id, [])):
            raise ApprovalDeniedError("duplicate decision")
        if request.expires_at and datetime.now(timezone.utc) >= datetime.fromisoformat(request.expires_at):
            state = ApprovalState.EXPIRED
        else:
            state = ApprovalState.APPROVED if approved and len(self._decisions.get(request_id, [])) + 1 >= request.required_approvals else ApprovalState.APPROVAL_REQUIRED if approved else ApprovalState.REJECTED
        decision = ApprovalDecision(request_id, request.transition_id, decider_id, state, reason).with_checksum()
        self._decisions.setdefault(request_id, []).append(decision)
        if self.audit:
            self.audit.append(decision)
        return decision

    def decisions(self, request_id: str) -> tuple[ApprovalDecision, ...]:
        return tuple(self._decisions.get(request_id, ()))
