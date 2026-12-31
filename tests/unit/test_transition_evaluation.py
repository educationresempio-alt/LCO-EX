from pathlib import Path

from lco.ai.policy import RiskLevel
from lco.transition import EvaluationState, EvidenceRequirement, TransitionAuditTrail, TransitionPolicyGate, TransitionStateStore


def gate(tmp_path: Path) -> TransitionPolicyGate:
    return TransitionPolicyGate(TransitionStateStore(tmp_path / "state"), TransitionAuditTrail(tmp_path / "audit.json"))


def test_ready_and_deterministic_score(tmp_path: Path) -> None:
    report = gate(tmp_path).evaluate("t1", ("REQ-1",), requirements=(EvidenceRequirement("REQ-1"),))
    assert report.readiness.state is EvaluationState.READY and report.evaluation.score == 1.0


def test_blocked_missing_evidence_and_high_approval(tmp_path: Path) -> None:
    assert gate(tmp_path).evaluate("t1", (), requirements=(EvidenceRequirement("REQ-1"),)).readiness.state is EvaluationState.BLOCKED
    report = gate(tmp_path).evaluate("t2", ("REQ-1",), risk=RiskLevel.HIGH, approvals=0)
    assert report.readiness.state is EvaluationState.APPROVAL_REQUIRED


def test_persisted_report_and_policy_violation(tmp_path: Path) -> None:
    checker = gate(tmp_path)
    report = checker.evaluate("t1", ("REQ-1",), risk=RiskLevel.BLOCKED)
    assert report.evaluation.violations and checker.load(report.evaluation.evaluation_id)["checksum"] == report.checksum()
