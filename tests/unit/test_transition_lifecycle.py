from pathlib import Path

import pytest

from lco.transition import CompensationMissingError, RollbackCoordinator, RollbackState, TransitionAuditTrail, TransitionContext, TransitionEngine, TransitionRequest, TransitionStateStore


def test_snapshot_audit_and_explicit_rollback(tmp_path: Path) -> None:
    result = TransitionEngine().create(TransitionRequest("inspect"), TransitionContext(("REQ-1",), readiness_score=1.0))
    store = TransitionStateStore(tmp_path / "state")
    snapshot = store.snapshot(result)
    audit = TransitionAuditTrail(tmp_path / "audit.json")
    coordinator = RollbackCoordinator(store, audit)
    request = coordinator.request(result.transition_id, "approval-1", "revert")
    called = []
    coordinator.register_compensation(result.transition_id, lambda: called.append(True))
    rollback = coordinator.execute(request, authorized=True)
    assert snapshot.checksum and rollback.state is RollbackState.ROLLED_BACK and called == [True]
    assert len(audit.records()) == 2


def test_missing_compensation_and_double_rollback_are_safe(tmp_path: Path) -> None:
    result = TransitionEngine().create(TransitionRequest("inspect"), TransitionContext(("REQ-1",), readiness_score=1.0))
    coordinator = RollbackCoordinator(TransitionStateStore(tmp_path / "state"), TransitionAuditTrail(tmp_path / "audit.json"))
    request = coordinator.request(result.transition_id, "approval-1", "revert")
    with pytest.raises(CompensationMissingError):
        coordinator.execute(request, authorized=True)
    coordinator.register_compensation(result.transition_id, lambda: None)
    first = coordinator.execute(request, authorized=True)
    assert coordinator.execute(request, authorized=True).rollback_id == first.rollback_id
