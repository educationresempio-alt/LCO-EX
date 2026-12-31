from __future__ import annotations

import hashlib
import time
from dataclasses import replace
from pathlib import Path

import pytest

from lco.real_actions import RealActionError, RealActionManager, RealActionStatus


def _manager(tmp_path: Path) -> RealActionManager:
    return RealActionManager(tmp_path / "state", tmp_path)


def _approved(manager: RealActionManager, record_id: str) -> None:
    manager.approve(record_id, user_confirmation_event="human-confirmation-test")
    manager.freeze(record_id)


def test_safe_local_real_action_plan_hash_checkpoint_verify_and_rollback(tmp_path: Path) -> None:
    target = tmp_path / "workspace" / "report.txt"
    target.parent.mkdir()
    target.write_text("prima", encoding="utf-8")
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(target, "dopo")
    original_hash = hashlib.sha256(target.read_bytes()).hexdigest()
    assert record.status is RealActionStatus.PREVIEW_READY
    assert len(record.plan.plan_hash) == 64
    _approved(manager, record.plan.action_id)
    result = manager.execute(record.plan.action_id)
    assert result.status is RealActionStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "dopo"
    assert result.preflight is not None and result.preflight.status == "PASS"
    assert result.dry_run is not None and result.dry_run.status == "PASS"
    assert result.checkpoint is not None
    manager.rollback(record.plan.action_id)
    assert manager.get(record.plan.action_id).status is RealActionStatus.ROLLED_BACK
    assert hashlib.sha256(target.read_bytes()).hexdigest() == original_hash
    events = [item["event"] for item in manager.history()[0]["events"]]
    assert {"PLAN_FROZEN", "PREFLIGHT_PASSED", "DRY_RUN_PASSED", "CHECKPOINT_CREATED", "COMPLETED", "ROLLBACK_COMPLETED"} <= set(events)


def test_plan_and_input_tampering_safe_abort(tmp_path: Path) -> None:
    target = tmp_path / "input.txt"
    target.write_text("original", encoding="utf-8")
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(target, "changed")
    _approved(manager, record.plan.action_id)
    target.write_text("tampered", encoding="utf-8")
    result = manager.execute(record.plan.action_id)
    assert result.status is RealActionStatus.SAFE_ABORT
    assert "hash input" in result.error
    assert target.read_text(encoding="utf-8") == "tampered"


def test_plan_hash_tampering_invalidates_approval(tmp_path: Path) -> None:
    target = tmp_path / "plan.txt"
    target.write_text("original", encoding="utf-8")
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(target, "changed")
    _approved(manager, record.plan.action_id)
    record.plan = replace(record.plan, target=str(tmp_path / "other.txt"))
    with pytest.raises(RealActionError):
        manager.execute(record.plan.action_id)
    assert manager.get(record.plan.action_id).status is RealActionStatus.SAFE_ABORT


def test_scope_overflow_and_dry_run_mismatch_are_blocked(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    target = tmp_path / "scope.txt"
    target.write_text("x", encoding="utf-8")
    record = manager.create_local_file_update(target, "y", max_records=1)
    _approved(manager, record.plan.action_id)
    preflight = manager.preflight(record.plan.action_id, requested_records=2)
    assert preflight.status == "FAIL"
    assert manager.get(record.plan.action_id).status is RealActionStatus.SAFE_ABORT

    other = manager.create_local_file_update(target, "z")
    _approved(manager, other.plan.action_id)
    assert manager.preflight(other.plan.action_id).status == "PASS"
    dry = manager.dry_run(other.plan.action_id, resolved_records=2)
    assert dry.status == "FAIL"
    assert manager.get(other.plan.action_id).status is RealActionStatus.SAFE_ABORT


def test_rejected_expired_and_outside_workspace_actions_do_not_execute(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    target = tmp_path / "rejected.txt"
    target.write_text("safe", encoding="utf-8")
    record = manager.create_local_file_update(target, "unsafe")
    manager.reject(record.plan.action_id)
    assert manager.get(record.plan.action_id).status is RealActionStatus.SAFE_ABORT
    with pytest.raises(RealActionError):
        manager.execute(record.plan.action_id)
    with pytest.raises(RealActionError):
        manager.create_local_file_update(tmp_path.parent / "outside.txt", "blocked")


def test_office_real_preparation_is_approval_bound_but_execution_disabled(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    record = manager.create_office_real_preparation(records_count=2)
    _approved(manager, record.plan.action_id)
    result = manager.execute(record.plan.action_id)
    assert result.status is RealActionStatus.SAFE_ABORT
    assert "disabilitate" in result.error
    assert result.plan.metadata["surf_writes"] == 0


def test_action_state_recovers_after_restart(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(tmp_path / "recover.txt", "value")
    _approved(manager, record.plan.action_id)
    reloaded = RealActionManager(tmp_path / "state", tmp_path)
    recovered = reloaded.get(record.plan.action_id)
    assert recovered.plan.plan_hash == record.plan.plan_hash
    assert recovered.status is RealActionStatus.FROZEN


def test_frozen_approval_is_persisted_for_resume(tmp_path: Path) -> None:
    target = tmp_path / "resume.txt"
    target.write_text("before", encoding="utf-8")
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(target, "after")
    _approved(manager, record.plan.action_id)
    reloaded = RealActionManager(tmp_path / "state", tmp_path)
    result = reloaded.execute(record.plan.action_id)
    assert result.status is RealActionStatus.COMPLETED
    assert target.read_text(encoding="utf-8") == "after"


def test_stop_before_execution_is_cooperative_and_audited(tmp_path: Path) -> None:
    target = tmp_path / "stopped.txt"
    target.write_text("safe", encoding="utf-8")
    manager = _manager(tmp_path)
    record = manager.create_local_file_update(target, "must-not-run")
    _approved(manager, record.plan.action_id)
    stopped = manager.stop(record.plan.action_id)
    assert stopped.status is RealActionStatus.SAFE_ABORT
    assert target.read_text(encoding="utf-8") == "safe"
    assert any(event["event"] == "EXECUTION_STOPPED" for event in stopped.as_dict()["events"])


def test_execution_timeout_fails_without_side_effect_completion(tmp_path: Path) -> None:
    manager = _manager(tmp_path)
    record = manager.create_plan(
        action_type="TIMEOUT_TEST",
        target="local-test",
        scope={"max_records": 1, "max_files": 0, "max_actions": 1, "timeout_seconds": 0.001},
        expected_changes={"ok": True},
        rollback_supported=False,
    )
    manager.register_executor("TIMEOUT_TEST", lambda _record: (time.sleep(0.02) or {"verified": True}))
    _approved(manager, record.plan.action_id)
    result = manager.execute(record.plan.action_id)
    assert result.status is RealActionStatus.FAILED
    assert "timeout" in result.error
