"""Deterministic transition evaluation and readiness policy gate."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Mapping
from uuid import uuid4

from lco.ai.policy import RiskLevel

from .engine import TransitionError
from .lifecycle import TransitionAuditTrail, TransitionStateStore


class EvaluationState(StrEnum):
    READY = "READY"
    NOT_READY = "NOT_READY"
    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    BLOCKED = "BLOCKED"


class EvaluationError(TransitionError):
    """Evaluation domain error."""


@dataclass(frozen=True)
class EvidenceRequirement:
    name: str
    required: bool = True


@dataclass(frozen=True)
class PolicyViolation:
    code: str
    reason: str
    blocking: bool = True


@dataclass(frozen=True)
class TransitionEvaluation:
    transition_id: str
    score: float
    state: EvaluationState
    evidence: tuple[str, ...]
    violations: tuple[PolicyViolation, ...] = ()
    reasons: tuple[str, ...] = ()
    evaluation_id: str = field(default_factory=lambda: str(uuid4()))

    def as_dict(self) -> dict[str, object]:
        return {"evaluation_id": self.evaluation_id, "transition_id": self.transition_id, "score": self.score, "state": self.state.value, "evidence": self.evidence, "violations": [item.__dict__ for item in self.violations], "reasons": self.reasons}


@dataclass(frozen=True)
class TransitionReadiness:
    transition_id: str
    state: EvaluationState
    score: float
    reasons: tuple[str, ...]
    evidence: tuple[str, ...]


@dataclass(frozen=True)
class EvaluationReport:
    evaluation: TransitionEvaluation
    readiness: TransitionReadiness
    created_at: str = field(default_factory=lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())

    def checksum(self) -> str:
        return hashlib.sha256(json.dumps({"evaluation": self.evaluation.as_dict(), "readiness": self.readiness.__dict__, "created_at": self.created_at}, sort_keys=True, default=str).encode()).hexdigest()


class TransitionPolicyGate:
    def __init__(self, store: TransitionStateStore, audit: TransitionAuditTrail, *, minimum_score: float = 0.5, high_risk_approvals: int = 2) -> None:
        self.store = store
        self.audit = audit
        self.minimum_score = minimum_score
        self.high_risk_approvals = high_risk_approvals
        self.metrics = {"evaluations": 0, "ready": 0, "not_ready": 0, "blocked": 0, "approval_required": 0}

    def evaluate(self, transition_id: str, evidence: tuple[str, ...], *, requirements: tuple[EvidenceRequirement, ...] = (), risk: RiskLevel = RiskLevel.LOW, approvals: int = 0, metadata: Mapping[str, str] | None = None) -> EvaluationReport:
        self.metrics["evaluations"] += 1
        unique = tuple(dict.fromkeys(item for item in evidence if item.strip()))
        missing = tuple(req.name for req in requirements if req.required and req.name not in unique)
        violations: list[PolicyViolation] = []
        if risk is RiskLevel.BLOCKED:
            violations.append(PolicyViolation("BLOCKED_RISK", "risk policy blocks this transition"))
        if risk is RiskLevel.HIGH and approvals < self.high_risk_approvals:
            violations.append(PolicyViolation("HIGH_APPROVALS", "high risk requires additional approvals", False))
        if missing:
            violations.append(PolicyViolation("MISSING_EVIDENCE", ",".join(missing)))
        score = round(min(1.0, len(unique) / max(1, len(requirements) or 1)), 3)
        if any(item.blocking for item in violations) or not unique:
            state, reason = EvaluationState.BLOCKED, ("blocking policy violation",) if violations else ("evidence is missing",)
            self.metrics["blocked"] += 1
        elif risk is RiskLevel.HIGH and approvals < self.high_risk_approvals:
            state, reason = EvaluationState.APPROVAL_REQUIRED, ("high risk approval required",)
            self.metrics["approval_required"] += 1
        elif score < self.minimum_score:
            state, reason = EvaluationState.NOT_READY, ("readiness score is below threshold",)
            self.metrics["not_ready"] += 1
        else:
            state, reason = EvaluationState.READY, ("evidence and policy requirements satisfied",)
            self.metrics["ready"] += 1
        evaluation = TransitionEvaluation(transition_id, score, state, unique, tuple(violations), tuple(reason))
        readiness = TransitionReadiness(transition_id, state, score, tuple(reason), unique)
        report = EvaluationReport(evaluation, readiness)
        self._persist(report)
        self.audit.append(transition_id, state.value, ";".join(reason))
        return report

    def _persist(self, report: EvaluationReport) -> None:
        payload = {"evaluation": report.evaluation.as_dict(), "readiness": report.readiness.__dict__, "created_at": report.created_at, "checksum": report.checksum()}
        self.store._write(self.store.root / f"{report.evaluation.evaluation_id}.evaluation.json", dict(payload))

    def load(self, evaluation_id: str) -> dict[str, object]:
        try:
            return json.loads((self.store.root / f"{evaluation_id}.evaluation.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EvaluationError("evaluation unavailable") from exc
