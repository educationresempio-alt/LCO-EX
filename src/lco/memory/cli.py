"""Stable, side-effect-free CLI commands for the 9.9 closure gate."""

from __future__ import annotations

import json
from dataclasses import asdict

from .closure_contracts import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryChapterSummary,
    MemoryClosureState,
    MemoryContractRegistry,
)
from .finalization import MemoryChapterFinalizer
from .runtime_validation import MemoryBaselineValidator, MemoryContractRegistryRuntime


def _baseline() -> MemoryBaselineManifest:
    return MemoryBaselineManifest(
        baseline_id="lco-memory-0.5",
        version="0.5",
        classification="LCO_ALPHA_DESKTOP_READY",
        test_count=79,
        executable_test_count=79,
        modules=("core", "persistence", "retrieval", "lifecycle", "governance", "observability"),
        contracts=("MemoryBaselineManifest", "MemoryClosureReport", "LearningTransitionContract"),
        schemas=("memory.v1",),
        events=("MemoryBaselineValidated", "MemoryChapterClosed"),
        policies=("DENY_BY_DEFAULT",),
        documentation=("README.md", "ARCHITECTURE.md"),
        known_limitations=("Critical Path Integration historical blocker",),
        artifacts=("wheel", "sdist", "Alpha bundle"),
    ).with_checksum()


def _summary() -> MemoryChapterSummary:
    baseline = _baseline()
    return MemoryChapterSummary(
        chapter_id="9.9",
        version="1.0",
        state=MemoryClosureState.DISCOVERED,
        completed_components=("contracts", "runtime validation", "finalization"),
        tests_passed=baseline.executable_test_count,
        tests_total=baseline.test_count,
        known_limitations=baseline.known_limitations,
    )


def run_memory_command(command: str) -> tuple[dict[str, object], int]:
    baseline = _baseline()
    if command == "baseline-check":
        result = MemoryBaselineValidator().validate(baseline, required_version="0.5", supported_schemas=("memory.v1",))
        return {"valid": result.valid, "errors": result.errors, "readiness_score": result.readiness_score}, 0 if result.valid else 1
    if command == "contracts":
        registry = MemoryContractRegistry(contracts={"MemoryBaselineManifest": "9.9.1", "MemoryClosureReport": "9.9.1"})
        return dict(MemoryContractRegistryRuntime.serialize(registry)), 0
    if command == "chapter-summary":
        return asdict(_summary()), 0
    if command == "transition-contract":
        return asdict(LearningTransitionContract("9.9", "10", False, "Learning Engine is not implemented")), 0
    if command == "closure-report":
        registry = MemoryContractRegistry(contracts={"MemoryClosureReport": "9.9.1"})
        report = MemoryChapterFinalizer().finalize(
            _summary(), baseline, registry,
            LearningTransitionContract("9.9", "10", False, "future boundary"),
            supported_schemas=("memory.v1",),
        )
        payload = asdict(report)
        payload["report_checksum"] = report.checksum()
        payload["chapter_10_readiness"] = "NOT_READY"
        payload["chapter_10_readiness_reason"] = "Git baseline and Chapter 10 handoff are not applied"
        return payload, 0 if report.release_ready else 1
    return {"error": f"unknown memory command: {command}"}, 2


def print_memory_command(command: str) -> int:
    payload, code = run_memory_command(command)
    print(json.dumps(payload, default=str, sort_keys=True))
    return code
