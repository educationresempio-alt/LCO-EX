from __future__ import annotations

import logging

import pytest

from lco.core.event_bus import EventBus
from lco.core.exceptions import VerificationExecutionError, VerificationValidationError
from lco.core.verification_models import (
    FailureType,
    VerificationContext,
    VerificationPolicy,
    VerificationStepResult,
    VerificationStepType,
)
from lco.verification.engine import VerificationEngine
from lco.verification.failure import FailureAnalyzer
from lco.verification.pipeline import VerificationPipeline
from lco.verification.repair import AutoRepairCoordinator
from lco.verification.retry import RetryController
from lco.verification.validator import VerificationValidator


class FakeStep:
    def __init__(
        self,
        step_type: VerificationStepType,
        outcomes: list[bool],
        *,
        retryable: bool = True,
    ) -> None:
        self._step_type = step_type
        self.outcomes = outcomes
        self.retryable = retryable
        self.calls = 0

    @property
    def step_type(self) -> VerificationStepType:
        return self._step_type

    def execute(self, context: VerificationContext, attempt: int) -> VerificationStepResult:
        index = min(self.calls, len(self.outcomes) - 1)
        passed = self.outcomes[index]
        self.calls += 1
        return VerificationStepResult(
            step=self.step_type,
            passed=passed,
            attempt=attempt,
            retryable=self.retryable,
            output="ok" if passed else "simulated failure",
            errors=[] if passed else ["failure"],
        )


class FakeRepair:
    def __init__(self, succeeds: bool = True) -> None:
        self.succeeds = succeeds
        self.calls = 0

    def repair(self, context, failure) -> bool:
        self.calls += 1
        return self.succeeds


def context() -> VerificationContext:
    return VerificationContext(execution_id="execution", workflow_id="workflow")


def build_engine(
    steps,
    *,
    policy=None,
    handlers=None,
    logger=None,
):
    bus = EventBus()
    events: list[str] = []
    bus.subscribe(None, lambda event: events.append(event.event_type))
    timer = iter([1.0, 1.001] * 100)
    engine = VerificationEngine(
        VerificationPipeline(steps),
        policy or VerificationPolicy(),
        FailureAnalyzer(),
        AutoRepairCoordinator(handlers),
        RetryController(),
        VerificationValidator(),
        bus,
        timer=timer.__next__,
        logger=logger or logging.getLogger("test.verification"),
    )
    return engine, events


def test_compile_positive_passes_quality_gate():
    engine, _ = build_engine([FakeStep(VerificationStepType.COMPILE, [True])])
    report = engine.verify(context())
    assert report.quality_gate_passed is True
    assert report.results[-1].step is VerificationStepType.COMPILE


def test_compile_negative_fails_quality_gate():
    step = FakeStep(VerificationStepType.COMPILE, [False], retryable=False)
    engine, _ = build_engine([step])
    report = engine.verify(context())
    assert report.quality_gate_passed is False
    assert report.failures[0].failure_type is FailureType.COMPILATION_ERROR


@pytest.mark.parametrize(
    "step_type",
    [VerificationStepType.UNIT_TEST, VerificationStepType.INTEGRATION_TEST],
)
def test_test_steps_positive(step_type):
    engine, _ = build_engine([FakeStep(step_type, [True])])
    assert engine.verify(context()).quality_gate_passed is True


def test_test_negative_is_classified():
    engine, _ = build_engine([FakeStep(VerificationStepType.UNIT_TEST, [False], retryable=False)])
    assert engine.verify(context()).failures[0].failure_type is FailureType.TEST_ERROR


@pytest.mark.parametrize(
    ("step_type", "failure_type"),
    [
        (VerificationStepType.LINT, FailureType.LINT_ERROR),
        (VerificationStepType.TYPE_CHECK, FailureType.TYPE_CHECK_ERROR),
        (VerificationStepType.ARCHITECTURE_CHECK, FailureType.ARCHITECTURE_ERROR),
        (VerificationStepType.DOCUMENTATION_CHECK, FailureType.DOCUMENTATION_ERROR),
        (VerificationStepType.GIT_CHECK, FailureType.GIT_ERROR),
        (VerificationStepType.SECURITY_CHECK, FailureType.SECURITY_ERROR),
    ],
)
def test_failure_analyzer_classifies_step(step_type, failure_type):
    result = VerificationStepResult(step=step_type, passed=False, errors=["broken"])
    assert FailureAnalyzer().analyze(result).failure_type is failure_type


def test_pipeline_preserves_configured_order():
    steps = [
        FakeStep(VerificationStepType.LINT, [True]),
        FakeStep(VerificationStepType.COMPILE, [True]),
    ]
    pipeline = VerificationPipeline(steps)
    assert pipeline.order() == [VerificationStepType.LINT, VerificationStepType.COMPILE]


def test_pipeline_rejects_empty_and_duplicate_steps():
    with pytest.raises(VerificationValidationError):
        VerificationPipeline([])
    duplicate = FakeStep(VerificationStepType.COMPILE, [True])
    with pytest.raises(VerificationValidationError):
        VerificationPipeline([duplicate, duplicate])


def test_simple_retry_reruns_only_failed_step():
    compile_step = FakeStep(VerificationStepType.COMPILE, [False, True])
    lint_step = FakeStep(VerificationStepType.LINT, [True])
    engine, events = build_engine(
        [compile_step, lint_step], policy=VerificationPolicy(maximum_attempts=2)
    )
    report = engine.verify(context())
    assert report.quality_gate_passed is True
    assert compile_step.calls == 2
    assert lint_step.calls == 1
    assert report.retry_count == 1
    assert "VerificationRetried" in events


def test_auto_repair_then_retry_succeeds():
    repair = FakeRepair()
    step = FakeStep(VerificationStepType.LINT, [False, True])
    engine, events = build_engine(
        [step],
        handlers={FailureType.LINT_ERROR: repair},
        policy=VerificationPolicy(maximum_attempts=2, allow_simple_retry=False),
    )
    report = engine.verify(context())
    assert report.quality_gate_passed is True
    assert repair.calls == 1
    assert report.repair_count == 1
    assert "AutoRepairStarted" in events
    assert "AutoRepairCompleted" in events


def test_retry_limit_stops_after_maximum_attempts():
    step = FakeStep(VerificationStepType.COMPILE, [False, False, True])
    engine, _ = build_engine([step], policy=VerificationPolicy(maximum_attempts=2))
    report = engine.verify(context())
    assert report.quality_gate_passed is False
    assert step.calls == 2
    assert report.retry_count == 1


def test_unrecoverable_failure_blocks_remaining_steps_without_executing_them():
    compile_step = FakeStep(VerificationStepType.COMPILE, [False], retryable=False)
    tests = FakeStep(VerificationStepType.UNIT_TEST, [True])
    engine, _ = build_engine([compile_step, tests])
    report = engine.verify(context())
    assert tests.calls == 0
    assert report.results[-1].step is VerificationStepType.UNIT_TEST
    assert report.results[-1].passed is False
    assert "Not executed" in report.results[-1].output


def test_report_is_complete_and_serializable():
    steps = [FakeStep(step_type, [True]) for step_type in VerificationStepType]
    engine, _ = build_engine(steps)
    report = engine.verify(context())
    assert len(report.results) == len(VerificationStepType)
    assert report.model_validate_json(report.model_dump_json()) == report


def test_statistics_track_pass_fail_retry_repair_and_duration():
    repair = FakeRepair()
    step = FakeStep(VerificationStepType.LINT, [False, True])
    engine, _ = build_engine([step], handlers={FailureType.LINT_ERROR: repair})
    engine.verify(context())
    metrics = engine.statistics()
    assert metrics.verification_count == 1
    assert metrics.passed_count == 1
    assert metrics.failed_count == 0
    assert metrics.retry_count == 1
    assert metrics.repaired_count == 1
    assert metrics.unrecoverable_failures == 0
    assert metrics.average_verification_ms > 0


def test_failed_statistics_track_unrecoverable_failure():
    engine, _ = build_engine([FakeStep(VerificationStepType.GIT_CHECK, [False], retryable=False)])
    engine.verify(context())
    metrics = engine.statistics()
    assert metrics.failed_count == 1
    assert metrics.unrecoverable_failures == 1


def test_required_success_events_are_emitted():
    engine, events = build_engine([FakeStep(VerificationStepType.COMPILE, [True])])
    engine.verify(context())
    assert events == ["VerificationStarted", "QualityGatePassed", "VerificationCompleted"]


def test_required_failure_events_are_emitted():
    engine, events = build_engine(
        [FakeStep(VerificationStepType.COMPILE, [False], retryable=False)]
    )
    engine.verify(context())
    assert events == [
        "VerificationStarted",
        "FailureAnalyzed",
        "QualityGateFailed",
        "VerificationFailed",
    ]


def test_mismatched_step_result_is_rejected():
    class InvalidStep(FakeStep):
        def execute(self, context, attempt):
            return VerificationStepResult(step=VerificationStepType.LINT, passed=True)

    engine, _ = build_engine([InvalidStep(VerificationStepType.COMPILE, [True])])
    with pytest.raises(VerificationExecutionError):
        engine.verify(context())


def test_unexpected_step_exception_is_classified_unknown_and_reported():
    class ExplodingStep(FakeStep):
        def execute(self, context, attempt):
            raise RuntimeError("internal details")

    engine, _ = build_engine([ExplodingStep(VerificationStepType.COMPILE, [True])])
    report = engine.verify(context())
    assert report.quality_gate_passed is False
    assert report.failures[0].failure_type is FailureType.UNKNOWN_ERROR
    assert report.results[0].errors == ["RuntimeError"]


def test_logging_contains_required_verification_fields(caplog):
    logger = logging.getLogger("test.verification-logging")
    engine, _ = build_engine([FakeStep(VerificationStepType.COMPILE, [True])], logger=logger)
    with caplog.at_level(logging.INFO, logger="test.verification-logging"):
        report = engine.verify(context())
    final = caplog.records[-1]
    assert final.verification_id == report.verification_id
    assert final.execution_id == "execution"
    assert final.workflow_id == "workflow"
    assert final.retry_count == 0


def test_result_evaluator_regression_remains_available():
    from lco.orchestrator.result_evaluator import ResultEvaluator

    assert (
        ResultEvaluator()
        .evaluate(
            implementation_succeeded=True,
            tests_passed=True,
        )
        .completion_allowed
        is True
    )
