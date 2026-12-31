"""Automatic quality-gate orchestration with bounded repair and retry."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from time import perf_counter

from lco.core.enums import EventSeverity
from lco.core.event_bus import EventBus
from lco.core.events import Event, EventType
from lco.core.exceptions import VerificationExecutionError
from lco.core.models import utc_now
from lco.core.verification_models import (
    FailureAnalysis,
    VerificationContext,
    VerificationPolicy,
    VerificationReport,
    VerificationSession,
    VerificationStatistics,
    VerificationStepResult,
)

from .failure import FailureAnalyzer
from .pipeline import VerificationPipeline
from .protocols import VerificationStep
from .repair import AutoRepairCoordinator
from .retry import RetryController
from .validator import VerificationValidator


class VerificationEngine:
    def __init__(
        self,
        pipeline: VerificationPipeline,
        policy: VerificationPolicy,
        analyzer: FailureAnalyzer,
        repair: AutoRepairCoordinator,
        retries: RetryController,
        validator: VerificationValidator,
        event_bus: EventBus,
        *,
        timer: Callable[[], float] = perf_counter,
        clock: Callable[[], datetime] = utc_now,
        logger: logging.Logger | None = None,
    ) -> None:
        validator.validate_pipeline(pipeline)
        self._pipeline = pipeline
        self._policy = policy
        self._analyzer = analyzer
        self._repair = repair
        self._retries = retries
        self._validator = validator
        self._event_bus = event_bus
        self._timer = timer
        self._clock = clock
        self._logger = logger or logging.getLogger(__name__)
        self._statistics = VerificationStatistics()
        self._durations: list[float] = []

    def verify(self, context: VerificationContext) -> VerificationReport:
        session = VerificationSession(
            execution_id=context.execution_id,
            workflow_id=context.workflow_id,
            created_at=self._clock(),
        )
        started = self._timer()
        self._statistics.verification_count += 1
        self._publish("VerificationStarted", session, {})
        results: list[VerificationStepResult] = []
        failures: list[FailureAnalysis] = []
        retry_count = 0
        repair_count = 0
        stopped_at: int | None = None
        for index, step in enumerate(self._pipeline.steps()):
            step_results, step_failures, retries, repairs, passed = self._run_step(
                session, context, step
            )
            results.extend(step_results)
            failures.extend(step_failures)
            retry_count += retries
            repair_count += repairs
            if not passed and self._policy.stop_on_unrecoverable:
                stopped_at = index
                break
        if stopped_at is not None:
            self._append_blocked_results(session, results, failures, stopped_at + 1)
        report = self._report(session, started, results, failures, retry_count, repair_count)
        self._validator.validate_report(report, self._pipeline)
        self._record_statistics(report)
        gate_event: str = (
            "QualityGatePassed" if report.quality_gate_passed else "QualityGateFailed"
        )
        self._publish(gate_event, session, {"passed": report.quality_gate_passed})
        completion_event: str = (
            "VerificationCompleted" if report.quality_gate_passed else "VerificationFailed"
        )
        self._publish(completion_event, session, {"passed": report.quality_gate_passed})
        self._log_report(report)
        return report

    def statistics(self) -> VerificationStatistics:
        return self._statistics.model_copy(deep=True)

    def _run_step(
        self,
        session: VerificationSession,
        context: VerificationContext,
        step: VerificationStep,
    ) -> tuple[list[VerificationStepResult], list[FailureAnalysis], int, int, bool]:
        results: list[VerificationStepResult] = []
        failures: list[FailureAnalysis] = []
        retries = 0
        repairs = 0
        for attempt in range(1, self._policy.maximum_attempts + 1):
            result = self._execute_step(step, context, attempt)
            results.append(result)
            if result.passed:
                return results, failures, retries, repairs, True
            failure = self._analyzer.analyze(result)
            failures.append(failure)
            self._publish("FailureAnalyzed", session, {"failure_type": failure.failure_type.value})
            repaired = self._attempt_repair(session, context, failure)
            repairs += repaired
            if not self._retries.may_retry(result, attempt, self._policy, repaired):
                return results, failures, retries, repairs, False
            retries += 1
            self._publish("VerificationRetried", session, {"step": step.step_type.value})
        return results, failures, retries, repairs, False

    def _execute_step(
        self, step: VerificationStep, context: VerificationContext, attempt: int
    ) -> VerificationStepResult:
        started = self._timer()
        try:
            result = step.execute(context, attempt)
        except Exception as error:
            self._logger.error(
                "verification step raised an unexpected exception",
                extra={
                    "event": "VerificationStepError",
                    "verification": step.step_type.value,
                    "execution_id": context.execution_id,
                    "workflow_id": context.workflow_id,
                    "exception_type": type(error).__name__,
                },
            )
            result = VerificationStepResult(
                step=step.step_type,
                passed=False,
                retryable=False,
                output="Verification step raised an unexpected exception",
                errors=[type(error).__name__],
                metadata={"unexpected_exception": True},
            )
        if result.step is not step.step_type:
            raise VerificationExecutionError("Verification step returned a mismatched result type")
        result = result.model_copy(
            update={"attempt": attempt, "duration_ms": max(0.0, (self._timer() - started) * 1000)}
        )
        self._logger.info(
            "verification step executed",
            extra={
                "event": "VerificationStep",
                "verification": step.step_type.value,
                "duration_ms": result.duration_ms,
                "result": "passed" if result.passed else "failed",
                "retry_count": attempt - 1,
                "execution_id": context.execution_id,
                "workflow_id": context.workflow_id,
            },
        )
        return result

    def _attempt_repair(
        self,
        session: VerificationSession,
        context: VerificationContext,
        failure: FailureAnalysis,
    ) -> bool:
        if not self._policy.allow_auto_repair or not failure.repairable:
            return False
        self._publish("AutoRepairStarted", session, {"step": failure.step.value})
        repaired = self._repair.repair(context, failure)
        self._publish("AutoRepairCompleted", session, {"repaired": repaired})
        return repaired

    def _append_blocked_results(
        self,
        session: VerificationSession,
        results: list[VerificationStepResult],
        failures: list[FailureAnalysis],
        start_index: int,
    ) -> None:
        for step in self._pipeline.steps()[start_index:]:
            result = VerificationStepResult(
                step=step.step_type,
                passed=False,
                retryable=False,
                output="Not executed after an unrecoverable quality-gate failure",
            )
            results.append(result)
            failure = self._analyzer.analyze(result)
            failures.append(failure)
            self._publish("FailureAnalyzed", session, {"failure_type": failure.failure_type.value})

    def _report(
        self,
        session: VerificationSession,
        started: float,
        results: list[VerificationStepResult],
        failures: list[FailureAnalysis],
        retry_count: int,
        repair_count: int,
    ) -> VerificationReport:
        latest = {result.step: result for result in results}
        passed = all(latest[step].passed for step in self._pipeline.order())
        completed_at = self._clock()
        return VerificationReport(
            verification_id=session.verification_id,
            execution_id=session.execution_id,
            workflow_id=session.workflow_id,
            started_at=session.created_at,
            completed_at=completed_at,
            duration_ms=max(0.0, (self._timer() - started) * 1000),
            quality_gate_passed=passed,
            results=results,
            failures=failures,
            retry_count=retry_count,
            repair_count=repair_count,
        )

    def _record_statistics(self, report: VerificationReport) -> None:
        self._statistics.passed_count += report.quality_gate_passed
        self._statistics.failed_count += not report.quality_gate_passed
        self._statistics.retry_count += report.retry_count
        self._statistics.repaired_count += report.repair_count
        self._statistics.unrecoverable_failures += not report.quality_gate_passed
        self._durations.append(report.duration_ms)
        self._statistics.average_verification_ms = sum(self._durations) / len(self._durations)

    def _publish(
        self, event_type: EventType | str, session: VerificationSession, payload: dict[str, object]
    ) -> None:
        self._event_bus.publish(
            Event(
                session_id=session.verification_id,
                event_type=event_type,
                source="verification-engine",
                severity=EventSeverity.INFO,
                payload={
                    "execution_id": session.execution_id,
                    "workflow_id": session.workflow_id,
                    **payload,
                },
            )
        )

    def _log_report(self, report: VerificationReport) -> None:
        self._logger.info(
            "verification completed",
            extra={
                "event": "VerificationCompleted",
                "verification_id": report.verification_id,
                "execution_id": report.execution_id,
                "workflow_id": report.workflow_id,
                "verification": "pipeline",
                "duration_ms": report.duration_ms,
                "result": "passed" if report.quality_gate_passed else "failed",
                "retry_count": report.retry_count,
            },
        )
