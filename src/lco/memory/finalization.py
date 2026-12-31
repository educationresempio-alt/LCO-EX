"""Deterministic orchestration for Memory Chapter 9.9 closure."""

from __future__ import annotations

from dataclasses import replace
from time import monotonic
from typing import Callable

from .closure_contracts import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryChapterSummary,
    MemoryClosureEvent,
    MemoryClosureEventType,
    MemoryClosureLogEntry,
    MemoryClosureReport,
    MemoryClosureState,
    MemoryClosureStatistics,
    MemoryContractRegistry,
)
from .runtime_validation import MemoryBaselineValidator, MemoryContractRegistryRuntime, MemoryHandoffValidator


class MemoryChapterFinalizer:
    """Run the closure contract chain without Git, I/O or Learning Engine calls."""

    def __init__(
        self,
        baseline_validator: MemoryBaselineValidator | None = None,
        registry_runtime: MemoryContractRegistryRuntime | None = None,
        handoff_validator: MemoryHandoffValidator | None = None,
        event_sink: Callable[[MemoryClosureEvent], None] | None = None,
        logger: Callable[[MemoryClosureLogEntry], None] | None = None,
    ) -> None:
        self.baseline_validator = baseline_validator or MemoryBaselineValidator()
        self.registry_runtime = registry_runtime or MemoryContractRegistryRuntime()
        self.handoff_validator = handoff_validator or MemoryHandoffValidator()
        self.event_sink = event_sink
        self.logger = logger
        self.events: list[MemoryClosureEvent] = []
        self.logs: list[MemoryClosureLogEntry] = []

    def finalize(
        self,
        summary: MemoryChapterSummary,
        baseline: MemoryBaselineManifest,
        registry: MemoryContractRegistry,
        handoff: LearningTransitionContract,
        *,
        required_version: str | None = None,
        supported_schemas: tuple[str, ...] = (),
        closure_id: str = "memory-closure",
    ) -> MemoryClosureReport:
        started = monotonic()
        self._emit(MemoryClosureEventType.CHAPTER_CLOSURE_STARTED, closure_id)
        errors: list[str] = []
        validation = self.baseline_validator.validate(
            baseline, required_version=required_version, supported_schemas=supported_schemas
        )
        errors.extend(validation.errors)
        self._emit(MemoryClosureEventType.BASELINE_VALIDATED, closure_id, {"valid": validation.valid})
        errors.extend(self.registry_runtime.validate(registry))
        self._emit(MemoryClosureEventType.CONTRACT_REGISTRY_CREATED, closure_id, {"count": self._registry_count(registry)})
        try:
            self.handoff_validator.validate(handoff)
        except Exception as exc:  # contract validators expose typed domain errors
            errors.append(str(exc))
        self._emit(MemoryClosureEventType.LEARNING_TRANSITION_CREATED, closure_id, {"allowed": handoff.allowed})
        duration_ms = round((monotonic() - started) * 1000, 3)
        failed = bool(errors) or summary.tests_failed > 0 or summary.blockers
        state = MemoryClosureState.FAILED if failed else MemoryClosureState.COMPLETED
        final_summary = replace(summary, state=state, blockers=tuple(errors) or summary.blockers)
        statistics = MemoryClosureStatistics(
            total_components=len(baseline.modules),
            completed_components=len(final_summary.completed_components),
            blocked_components=len(final_summary.blockers),
            tests_passed=baseline.executable_test_count,
            tests_failed=summary.tests_failed,
            validation_errors=len(errors),
            events_emitted=len(self.events) + 1,
            total_modules=len(baseline.modules),
            total_contracts=len(registry.contracts),
            total_events=len(registry.events),
            total_policies=len(registry.policies),
            total_schemas=len(registry.schemas),
            total_tests=baseline.test_count,
            benchmark_count=len(baseline.benchmarks),
            documentation_files=len(baseline.documentation),
            known_limitations_count=len(baseline.known_limitations),
            closure_duration_ms=duration_ms,
            readiness_score=validation.readiness_score if not failed else 0.0,
        )
        report = MemoryClosureReport(
            summary=final_summary,
            baseline=baseline,
            statistics=statistics,
            release_ready=not failed,
            verification_results={"baseline": "PASS" if validation.valid else "FAIL", "registry": "PASS" if not self.registry_runtime.validate(registry) else "FAIL"},
            frozen_contracts=baseline.contracts,
            updated_documents=baseline.documentation,
            baseline_created=True,
            git_state="NOT_USED",
            handoff_ready=not handoff.allowed and not errors,
            residual_issues=tuple(errors),
        )
        self._emit(MemoryClosureEventType.CLOSURE_REPORT_CREATED, closure_id, {"release_ready": report.release_ready})
        self._emit(
            MemoryClosureEventType.CHAPTER_CLOSED if report.release_ready else MemoryClosureEventType.CHAPTER_CLOSURE_FAILED,
            closure_id,
            {"release_ready": report.release_ready},
        )
        self._log(closure_id, baseline, duration_ms, "PASS" if report.release_ready else "FAIL", len(errors))
        return report

    @staticmethod
    def _registry_count(registry: MemoryContractRegistry) -> int:
        return sum(len(values) for values in registry.as_dict().values())

    def _emit(self, event_type: MemoryClosureEventType, correlation_id: str, payload: dict[str, object] | None = None) -> None:
        event = MemoryClosureEvent(event_type=event_type, correlation_id=correlation_id, payload=payload or {})
        self.events.append(event)
        if self.event_sink:
            self.event_sink(event)

    def _log(self, closure_id: str, baseline: MemoryBaselineManifest, duration_ms: float, result: str, errors: int) -> None:
        entry = MemoryClosureLogEntry(
            closure_id=closure_id,
            baseline_id=baseline.baseline_id,
            chapter="9.9",
            version=baseline.version,
            validation_step="closure",
            duration_ms=duration_ms,
            result=result,
            error_count=errors,
            correlation_id=closure_id,
        )
        self.logs.append(entry)
        if self.logger:
            self.logger(entry)
