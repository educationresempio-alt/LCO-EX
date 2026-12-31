from lco.memory import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryChapterFinalizer,
    MemoryChapterSummary,
    MemoryClosureState,
    MemoryContractRegistry,
)


def baseline() -> MemoryBaselineManifest:
    return MemoryBaselineManifest(
        baseline_id="b-final",
        version="0.5",
        classification="MEMORY_BASELINE",
        test_count=77,
        executable_test_count=77,
        modules=("core", "persistence"),
        contracts=("MemoryBaselineManifest", "MemoryClosureReport"),
        schemas=("memory.v1",),
        events=("MemoryBaselineValidated", "MemoryChapterClosed"),
        policies=("DENY_BY_DEFAULT",),
        documentation=("README.md",),
        benchmarks={"closure_ms": 1.0},
    ).with_checksum()


def summary(failed: int = 0) -> MemoryChapterSummary:
    return MemoryChapterSummary(
        chapter_id="9.9",
        version="1.0",
        state=MemoryClosureState.DISCOVERED,
        completed_components=("contracts",),
        tests_passed=77,
        tests_total=77,
        tests_failed=failed,
    )


def test_positive_closure_emits_events_and_safe_log() -> None:
    events: list[object] = []
    registry = MemoryContractRegistry(contracts={"MemoryClosureReport": "9.9.1"})
    finalizer = MemoryChapterFinalizer(event_sink=events.append)
    report = finalizer.finalize(summary(), baseline(), registry, LearningTransitionContract("9.9", "10", False, "future"), supported_schemas=("memory.v1",))
    assert report.release_ready is True
    assert report.summary.state is MemoryClosureState.COMPLETED
    assert report.statistics.readiness_score == 100.0
    assert report.checksum()
    assert len(events) >= 5
    assert finalizer.logs[0].baseline_id == "b-final"


def test_failed_closure_is_typed_and_does_not_claim_readiness() -> None:
    registry = MemoryContractRegistry()
    report = MemoryChapterFinalizer().finalize(summary(), baseline(), registry, LearningTransitionContract("9.9", "10", False, "future"), supported_schemas=("other",))
    assert report.release_ready is False
    assert report.summary.state is MemoryClosureState.FAILED
    assert report.statistics.readiness_score == 0.0
    assert report.residual_issues
