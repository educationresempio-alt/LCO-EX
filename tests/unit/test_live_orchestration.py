from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.orchestration.live import (
    ConcurrencyLockManager,
    ErrorClass,
    JobState,
    LiveOrchestrationEngine,
    MeasurementKind,
    OrchestrationError,
    OrchestrationProfile,
    PersistentStateStore,
    ProviderAccount,
    ProviderId,
    ProviderStatus,
    QuotaErrorClassifier,
    TaskFallbackRouter,
)


class FakeRegistry:
    def __init__(self, available: tuple[ProviderId, ...] = tuple(ProviderId)) -> None:
        self.available = set(available)

    def discover(self) -> dict[ProviderId, ProviderStatus]:
        return {
            item: ProviderStatus(item, item in self.available, executable=f"{item.value}.cmd")
            for item in ProviderId
        }


def engine(tmp_path: Path, available: tuple[ProviderId, ...] = tuple(ProviderId)) -> LiveOrchestrationEngine:
    return LiveOrchestrationEngine(PersistentStateStore(tmp_path), FakeRegistry(available))  # type: ignore[arg-type]


def queued(engine_: LiveOrchestrationEngine):
    return engine_.create_job("project-01", "validate a controlled change")


def test_required_job_states_are_explicit() -> None:
    expected = {
        "CREATED", "PLANNED", "QUEUED", "ASSIGNED", "RUNNING", "WAITING_PROVIDER",
        "WAITING_HUMAN_APPROVAL", "PAUSED", "PAUSED_QUOTA_KIMI", "PAUSED_QUOTA_CODEX",
        "PAUSED_AUTH_REQUIRED", "PAUSED_LOCAL_MODEL_ERROR", "PAUSED_NETWORK_ERROR",
        "PAUSED_TOOL_ERROR", "REASSIGNMENT_PENDING", "RESUMING", "VERIFYING", "COMPLETED",
        "FAILED_RECOVERABLE", "FAILED_NON_RECOVERABLE", "CANCELLED", "ROLLING_BACK", "ROLLED_BACK",
    }
    assert {state.value for state in JobState} == expected


def test_cloud_assignment_requires_consent_and_provider_cannot_complete(tmp_path: Path) -> None:
    service = engine(tmp_path)
    job = queued(service)
    assert service.assign(job.job_id, ProviderId.CODEX).state is JobState.WAITING_HUMAN_APPROVAL
    service.approve_assignment(job.job_id)
    assigned = service.assign(job.job_id, ProviderId.CODEX, consent=True, files=("src/lco/example.py",))
    running = service.start_attempt(assigned.job_id)
    verifying = service.provider_result(running.job_id, running.attempts[-1].attempt_id, output_summary="done")
    assert verifying.state is JobState.VERIFYING
    complete = service.verify(verifying.job_id, diff_allowed=True, parsed=True, compiled=True, linted=True, tests_passed=True, post_condition=True)
    assert complete.state is JobState.COMPLETED


def test_persistence_checkpoint_resume_reassignment_and_attempt_history(tmp_path: Path) -> None:
    first = engine(tmp_path)
    job = queued(first)
    assigned = first.assign(job.job_id, ProviderId.LOCAL, consent=True)
    paused = first.pause_for_error(assigned.job_id, ProviderId.LOCAL, ErrorClass.MODEL_MISSING)
    assert paused.state is JobState.PAUSED_LOCAL_MODEL_ERROR
    package = first.resume_package(paused.job_id)
    assert package["task_id"] == job.task_id
    restored = engine(tmp_path)
    assert restored.jobs[job.job_id].state is JobState.PAUSED_LOCAL_MODEL_ERROR
    restored.resume(job.job_id)
    reassign = restored.reassign(job.job_id, ProviderId.KIMI, consent=True)
    assert reassign.task_id == job.task_id
    assert len(reassign.attempts) == 2
    assert reassign.checkpoints


@pytest.mark.parametrize(
    ("initial", "replacement"),
    ((ProviderId.CODEX, ProviderId.LOCAL), (ProviderId.LOCAL, ProviderId.CODEX)),
)
def test_provider_to_provider_reassignment_preserves_task_and_creates_attempt(
    tmp_path: Path, initial: ProviderId, replacement: ProviderId
) -> None:
    service = engine(tmp_path)
    job = queued(service)
    assigned = service.assign(job.job_id, initial, consent=True)
    service.pause_for_error(assigned.job_id, initial, ErrorClass.TIMEOUT)
    resumed = service.reassign(job.job_id, replacement, consent=True)
    assert resumed.task_id == job.task_id
    assert [attempt.provider_id for attempt in resumed.attempts] == [initial, replacement]


def test_quota_error_mapping_recovery_and_rollback(tmp_path: Path) -> None:
    service = engine(tmp_path)
    job = queued(service)
    paused = service.pause_for_error(job.job_id, ProviderId.KIMI, ErrorClass.QUOTA_KIMI)
    assert paused.state is JobState.PAUSED_QUOTA_KIMI
    assert "wait_for_provider" in service.recovery_plan(job.job_id)["actions"]
    rolled_back = service.rollback(job.job_id)
    assert rolled_back.state is JobState.ROLLED_BACK


def test_lock_conflict_and_release_after_verification(tmp_path: Path) -> None:
    service = engine(tmp_path)
    first = queued(service)
    service.assign(first.job_id, ProviderId.LOCAL, files=("src/lco/shared.py",), consent=True)
    second = queued(service)
    with pytest.raises(OrchestrationError, match="conflicting"):
        service.assign(second.job_id, ProviderId.LOCAL, files=("src/lco/shared.py",), consent=True)
    service.start_attempt(first.job_id)
    service.provider_result(first.job_id, service.jobs[first.job_id].attempts[-1].attempt_id, output_summary="ready")
    service.verify(first.job_id, diff_allowed=True, parsed=True, compiled=True, linted=True, tests_passed=True, post_condition=True)
    assert service.assign(second.job_id, ProviderId.LOCAL, files=("src/lco/shared.py",), consent=True).lock_id


def test_accounts_are_fingerprinted_without_credentials_or_plan_claims(tmp_path: Path) -> None:
    service = engine(tmp_path)
    account = ProviderAccount.create(ProviderId.KIMI, "team account", "starter")
    service.register_account(account)
    reloaded = PersistentStateStore(tmp_path).load_accounts()[account.fingerprint]
    assert reloaded.alias == "team account"
    assert reloaded.verified_plan is None
    assert "team account" not in account.fingerprint


def test_router_profiles_telemetry_and_structured_error_classification(tmp_path: Path) -> None:
    statuses = FakeRegistry((ProviderId.LOCAL, ProviderId.CODEX)).discover()
    choice = TaskFallbackRouter().choose(OrchestrationProfile.PRIVACY, statuses)
    assert choice.primary is ProviderId.LOCAL
    assert QuotaErrorClassifier().classify(ProviderId.CODEX, structured_code="QUOTA_EXHAUSTED") is ErrorClass.QUOTA_CODEX
    service = engine(tmp_path)
    job = queued(service)
    service.record_telemetry(job.job_id, "estimated_cost", 0.0, MeasurementKind.ESTIMATED, "USD")
    restored = engine(tmp_path)
    assert restored.jobs[job.job_id].telemetry["estimated_cost"].kind is MeasurementKind.ESTIMATED


def test_audit_redacts_sensitive_keys_and_dashboard_lists_suspended_jobs(tmp_path: Path) -> None:
    service = engine(tmp_path)
    job = queued(service)
    service.store.audit("test", {"token": "must-not-leak", "message": "safe"})
    service.pause_for_error(job.job_id, ProviderId.LOCAL, ErrorClass.OLLAMA_OFFLINE)
    audit = (tmp_path / "live_orchestration_audit.jsonl").read_text(encoding="utf-8")
    assert "must-not-leak" not in audit
    assert "[REDACTED]" in audit
    dashboard = service.dashboard()
    assert dashboard["summary"]["suspended"] == 1
    json.dumps(dashboard)


@pytest.mark.parametrize(
    ("provider", "code", "expected"),
    (
        (ProviderId.KIMI, "QUOTA_EXHAUSTED", ErrorClass.QUOTA_KIMI),
        (ProviderId.CODEX, "AUTH_EXPIRED", ErrorClass.AUTH_REQUIRED),
        (ProviderId.LOCAL, "INVALID_JSON", ErrorClass.INVALID_RESPONSE),
        (ProviderId.LOCAL, "TIMEOUT", ErrorClass.TIMEOUT),
        (ProviderId.LOCAL, "PROCESS_EXITED", ErrorClass.PROCESS_TERMINATED),
    ),
)
def test_structured_provider_error_cases_are_classified(
    provider: ProviderId, code: str, expected: ErrorClass
) -> None:
    assert QuotaErrorClassifier().classify(provider, structured_code=code) is expected


def test_lock_manager_requires_positive_ttl(tmp_path: Path) -> None:
    with pytest.raises(OrchestrationError, match="ttl"):
        ConcurrencyLockManager(PersistentStateStore(tmp_path)).acquire("task", (), "owner", 0)


def test_stale_locks_are_released_but_live_locks_are_preserved(tmp_path: Path) -> None:
    store = PersistentStateStore(tmp_path)
    manager = ConcurrencyLockManager(store)
    stale = manager.acquire("stale", ("fixture.txt",), "job", ttl_seconds=1)
    locks = store.load_locks()
    locks[stale]["expires_at"] = 0
    store.save_locks(locks)
    assert manager.cleanup_expired() == (stale,)
    live = manager.acquire("live", ("fixture.txt",), "job", ttl_seconds=60)
    assert manager.cleanup_expired() == ()
    assert live in store.load_locks()
