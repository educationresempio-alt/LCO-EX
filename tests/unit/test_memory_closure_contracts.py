from dataclasses import asdict

import pytest

from lco.memory import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryChapterSummary,
    MemoryClosureEvent,
    MemoryClosureEventType,
    MemoryClosureMetric,
    MemoryClosureReport,
    MemoryClosureState,
    MemoryClosureStatistics,
    MemoryContractRegistry,
)
from lco.memory.closure_contracts import MemoryContractError


def test_closure_contracts_are_serializable_and_typed() -> None:
    baseline = MemoryBaselineManifest(
        baseline_id="baseline-1",
        version="0.1.0a4",
        classification="LCO_ALPHA_DESKTOP_READY",
        test_count=71,
        executable_test_count=71,
        artifacts=("wheel", "sdist"),
    )
    summary = MemoryChapterSummary(
        chapter_id="9.9",
        version="1.0",
        state=MemoryClosureState.DISCOVERED,
        tests_total=71,
    )
    report = MemoryClosureReport(
        summary=summary,
        baseline=baseline,
        statistics=MemoryClosureStatistics(total_components=10),
        release_ready=False,
    )
    payload = asdict(report)
    assert payload["summary"]["state"] == MemoryClosureState.DISCOVERED
    assert payload["baseline"]["version"] == "0.1.0a4"


def test_registry_rejects_duplicate_contracts() -> None:
    registry = MemoryContractRegistry()
    registry.register("MemoryChapterFinalizer", "9.9.1")
    assert registry.version_of("MemoryChapterFinalizer") == "9.9.1"
    with pytest.raises(MemoryContractError):
        registry.register("MemoryChapterFinalizer", "9.9.2")


def test_events_and_learning_handoff_are_explicit() -> None:
    event = MemoryClosureEvent(MemoryClosureEventType.RELEASE_READY)
    handoff = LearningTransitionContract("9.9", "10", False, "Learning Engine not implemented")
    assert event.event_type.value == "MemoryReleaseReady"
    assert handoff.allowed is False
    assert MemoryClosureMetric.READINESS_SCORE.value == "readiness_score"
