from pathlib import Path

import pytest

from lco.ai.policy import RiskLevel
from lco.transition import ApprovalAuditStore, ApprovalDeniedError, ApprovalGate, ApprovalPolicy, TransitionContext, TransitionEngine, TransitionRequest


def draft(tmp_path: Path):
    return TransitionEngine(tmp_path / "transitions").create(TransitionRequest("inspect"), TransitionContext(("REQ-1",), readiness_score=1.0))


def test_approval_and_persistence_audit(tmp_path: Path) -> None:
    gate = ApprovalGate(ApprovalPolicy(("alice",)), ApprovalAuditStore(tmp_path / "audit.json"))
    request = gate.request(draft(tmp_path))
    decision = gate.decide(request.request_id, "alice", True, "reviewed")
    assert decision.state.value == "APPROVED"
    assert len(ApprovalAuditStore(tmp_path / "audit.json").records()) == 1


def test_unauthorized_duplicate_and_reason_are_rejected(tmp_path: Path) -> None:
    gate = ApprovalGate(ApprovalPolicy(("alice",)))
    request = gate.request(draft(tmp_path))
    with pytest.raises(ApprovalDeniedError):
        gate.decide(request.request_id, "bob", True, "no")
    with pytest.raises(ApprovalDeniedError):
        gate.decide(request.request_id, "alice", True, "")
    gate.decide(request.request_id, "alice", True, "ok")
    with pytest.raises(ApprovalDeniedError):
        gate.decide(request.request_id, "alice", True, "again")


def test_high_risk_requires_two_distinct_deciders(tmp_path: Path) -> None:
    gate = ApprovalGate(ApprovalPolicy(("alice", "bob"), high_risk_approvals=2))
    request = gate.request(draft(tmp_path), risk=RiskLevel.HIGH)
    assert gate.decide(request.request_id, "alice", True, "first").state.value == "APPROVAL_REQUIRED"
    assert gate.decide(request.request_id, "bob", True, "second").state.value == "APPROVED"
