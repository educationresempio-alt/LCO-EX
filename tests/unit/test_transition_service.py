from pathlib import Path

from lco.ai.policy import RiskLevel
from lco.transition import EvaluationState, TransitionApplicationService, TransitionState


def test_service_end_to_end_draft_evaluate_and_snapshot(tmp_path: Path) -> None:
    service = TransitionApplicationService(tmp_path)
    result = service.create("inspect transition", ("REQ-1",))
    report = service.evaluate(result.transition_id, ("REQ-1",), risk=RiskLevel.LOW)
    assert result.state is TransitionState.DRAFT and report.readiness.state is EvaluationState.READY
    assert service.snapshot(result.transition_id).transition_id == result.transition_id
    assert result.transition_id in service.list_ids()


def test_service_blocks_without_evidence(tmp_path: Path) -> None:
    service = TransitionApplicationService(tmp_path)
    result = service.create("needs evidence")
    assert result.state is TransitionState.BLOCKED
