"""Application orchestration for governed transitions; no action execution."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lco.ai.policy import RiskLevel

from .approval import ApprovalAuditStore, ApprovalGate, ApprovalPolicy, ApprovalRequest
from .engine import TransitionContext, TransitionEngine, TransitionRequest, TransitionResult
from .evaluation import EvaluationReport, EvidenceRequirement, TransitionPolicyGate
from .lifecycle import RollbackCoordinator, TransitionAuditTrail, TransitionSnapshot, TransitionStateStore


@dataclass
class TransitionApplicationService:
    root: Path

    def __post_init__(self) -> None:
        self.state = TransitionStateStore(self.root / "transitions")
        self.audit = TransitionAuditTrail(self.root / "transition-audit.json")
        self.engine = TransitionEngine(self.root / "transitions")
        self.approvals = ApprovalGate(ApprovalPolicy(), ApprovalAuditStore(self.root / "approval-audit.json"))
        self.evaluator = TransitionPolicyGate(self.state, self.audit)
        self.rollback = RollbackCoordinator(self.state, self.audit)

    def create(self, objective: str, evidence: tuple[str, ...] = ()) -> TransitionResult:
        result = self.engine.create(TransitionRequest(objective), TransitionContext(evidence, readiness_score=1.0 if evidence else 0.0))
        self.state.snapshot(result)
        self.audit.append(result.transition_id, result.state.value, result.reason)
        return result

    def evaluate(self, transition_id: str, evidence: tuple[str, ...], *, risk: RiskLevel = RiskLevel.LOW) -> EvaluationReport:
        return self.evaluator.evaluate(transition_id, evidence, requirements=tuple(EvidenceRequirement(item) for item in evidence), risk=risk)

    def request_approval(self, transition: TransitionResult, *, risk: RiskLevel = RiskLevel.MEDIUM) -> ApprovalRequest:
        return self.approvals.request(transition, risk=risk)

    def list_ids(self) -> list[str]:
        return sorted(path.stem for path in self.root.joinpath("transitions").glob("*.json") if not path.name.endswith((".snapshot.json", ".evaluation.json", ".rollback.json")))

    def snapshot(self, transition_id: str) -> TransitionSnapshot:
        path = self.root / "transitions" / f"{transition_id}.snapshot.json"
        data = __import__("json").loads(path.read_text(encoding="utf-8"))
        return TransitionSnapshot(data["transition_id"], data["state"], data["reason"], data["created_at"], data["checksum"])
