"""Deterministic stress coverage for persistent multi-provider job governance."""
from __future__ import annotations

from pathlib import Path

from lco.orchestration.live import (
    ErrorClass,
    JobState,
    LiveOrchestrationEngine,
    PersistentStateStore,
    ProviderId,
    ProviderStatus,
)


class _Registry:
    def discover(self) -> dict[ProviderId, ProviderStatus]:
        return {provider: ProviderStatus(provider, True) for provider in ProviderId}


def test_twenty_jobs_fifty_controlled_operations_persist_without_conflicts(tmp_path: Path) -> None:
    engine = LiveOrchestrationEngine(PersistentStateStore(tmp_path), _Registry())  # type: ignore[arg-type]
    jobs = [engine.create_job("stress", f"fixture task {index}") for index in range(20)]
    operations = 0
    for index, job in enumerate(jobs):
        provider = (ProviderId.LOCAL, ProviderId.CODEX, ProviderId.KIMI)[index % 3]
        assigned = engine.assign(job.job_id, provider, files=(f"fixtures/{index}.txt",), consent=True)
        operations += 1
        if index % 5 == 0:
            paused = engine.pause_for_error(assigned.job_id, provider, ErrorClass.QUOTA_KIMI if provider is ProviderId.KIMI else ErrorClass.TIMEOUT)
            assert paused.state.value.startswith("PAUSED")
            engine.resume(job.job_id)
            assigned = engine.reassign(job.job_id, ProviderId.LOCAL, files=(f"fixtures/{index}.txt",), consent=True)
            operations += 2
        running = engine.start_attempt(assigned.job_id)
        verifying = engine.provider_result(running.job_id, running.attempts[-1].attempt_id, output_summary="fixture result", files_modified=(f"fixtures/{index}.txt",))
        completed = engine.verify(verifying.job_id, diff_allowed=True, parsed=True, compiled=True, linted=True, tests_passed=True, post_condition=True)
        assert completed.state is JobState.COMPLETED
        operations += 3
    assert operations >= 50
    restored = LiveOrchestrationEngine(PersistentStateStore(tmp_path), _Registry())  # type: ignore[arg-type]
    assert len(restored.jobs) == 20
    assert all(job.state is JobState.COMPLETED for job in restored.jobs.values())
    assert not PersistentStateStore(tmp_path).load_locks()
