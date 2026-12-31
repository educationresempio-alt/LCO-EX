from pathlib import Path

import pytest

from lco.ai.actions import (
    ActionAuditLog,
    ActionExecutor,
    ActionNotAuthorizedError,
    ActionState,
    ActionValidationError,
    create_safe_registry,
)


def test_propose_approve_execute_and_audit(tmp_path: Path) -> None:
    registry = create_safe_registry(tmp_path)
    audit = ActionAuditLog()
    executor = ActionExecutor(registry, audit)
    target = tmp_path / "safe"
    proposal = registry.propose("create_folder", {"path": str(target)}, "create", "MEDIUM")
    approved = executor.approve(proposal)
    executed, result = executor.execute(approved)
    assert executed.state is ActionState.EXECUTED
    assert Path(result) == target and target.is_dir()
    assert len(audit.entries) == 2


def test_reject_and_double_execution_are_blocked(tmp_path: Path) -> None:
    registry = create_safe_registry(tmp_path)
    executor = ActionExecutor(registry)
    proposal = registry.propose("show_status", {}, "status")
    rejected = executor.reject(proposal)
    assert rejected.state is ActionState.REJECTED
    with pytest.raises(ActionNotAuthorizedError):
        executor.execute(rejected)
    approved = executor.approve(registry.propose("show_status", {}, "status"))
    executor.execute(approved)
    with pytest.raises(ActionNotAuthorizedError):
        executor.execute(approved)


def test_allowlist_and_path_validation(tmp_path: Path) -> None:
    registry = create_safe_registry(tmp_path)
    with pytest.raises(ActionNotAuthorizedError):
        registry.propose("delete_everything", {}, "bad")
    with pytest.raises(ActionValidationError):
        proposal = registry.propose("create_folder", {"path": str(tmp_path / ".." / "outside")}, "bad")
        ActionExecutor(registry).approve(proposal)
