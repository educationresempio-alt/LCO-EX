# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py and Verification contracts.
# Not guaranteed to be byte-identical to the lost original.

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EvaluationResult:
    """Deterministic completion decision for an implementation outcome."""

    completion_allowed: bool
    summary: str
    blocking_errors: tuple[str, ...] = ()


class ResultEvaluator:
    """Evaluate implementation and test outcomes without executing anything."""

    def evaluate(
        self,
        *,
        implementation_succeeded: bool,
        tests_passed: bool,
        blocking_errors: tuple[str, ...] | list[str] = (),
        cancellation_requested: bool = False,
    ) -> EvaluationResult:
        errors = tuple(blocking_errors)
        allowed = implementation_succeeded and tests_passed and not errors and not cancellation_requested
        if cancellation_requested:
            summary = "completion cancelled"
        elif errors:
            summary = "completion blocked by errors"
        elif allowed:
            summary = "completion allowed"
        else:
            summary = "completion not allowed"
        return EvaluationResult(completion_allowed=allowed, summary=summary, blocking_errors=errors)
