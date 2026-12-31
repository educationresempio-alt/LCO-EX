from pathlib import Path

import pytest

from lco.transition import TransitionContext, TransitionEngine, TransitionRequest, TransitionState, TransitionValidationError


def test_valid_request_creates_draft_and_reopens(tmp_path: Path) -> None:
    engine = TransitionEngine(tmp_path)
    result = engine.create(TransitionRequest("inspect governed transition"), TransitionContext(("REQ-1",), readiness_score=1.0))
    assert result.state is TransitionState.DRAFT
    reopened = engine.load(result.transition_id)
    assert reopened.checksum == result.checksum and reopened.evidence == ("REQ-1",)
    assert engine.metrics["drafts"] == 1


def test_insufficient_context_is_blocked_without_execution(tmp_path: Path) -> None:
    result = TransitionEngine(tmp_path).create(TransitionRequest("needs evidence"), TransitionContext())
    assert result.state is TransitionState.BLOCKED
    assert "TransitionBlocked" in result.events


def test_invalid_request_is_typed_error(tmp_path: Path) -> None:
    with pytest.raises(TransitionValidationError):
        TransitionEngine(tmp_path).create(TransitionRequest(""), TransitionContext(("REQ-1",)))
