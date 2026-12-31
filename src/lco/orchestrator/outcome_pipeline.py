# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-14 unified outcome contract and action-execution safety contract.

from __future__ import annotations

from typing import Any

from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.outcome_models import OutcomeStatus, UnifiedOutcome


class OutcomePipeline:
    def __init__(
        self, verification: Any = None, readiness: Any = None,
        finalizer: Any = None, persist: Any = None,
    ) -> None:
        self.verification = verification
        self.readiness = readiness
        self.finalizer = finalizer
        self.persist = persist

    def process(
        self, result: TaskResult, metadata: dict[str, Any] | None = None
    ) -> UnifiedOutcome:
        meta = metadata or {}
        output = result.output if isinstance(result.output, dict) else {}
        intent_class = str(meta.get("intent_class", output.get("intent_class", "")))
        operational = intent_class in {"WRITE_ACTION", "DESTRUCTIVE_ACTION"}
        attempts = int(output.get("attempts", meta.get("attempts", 0)) or 0)
        verification_payload = output.get("verification", result.verification)

        if result.status is TaskResultStatus.PLANNED or intent_class == "PLAN_ONLY":
            return UnifiedOutcome(
                status=OutcomeStatus.PLANNED,
                execution=result,
                reason="plan created without external action",
                attempts=attempts,
                metadata=meta,
            )
        if result.status is TaskResultStatus.CANCELLED:
            return UnifiedOutcome(
                status=OutcomeStatus.CANCELLED,
                execution=result,
                reason="execution cancelled",
                attempts=attempts,
                metadata=meta,
            )
        if result.status is TaskResultStatus.UNAVAILABLE:
            status = (
                OutcomeStatus.BLOCKED_POLICY
                if "BLOCKED_POLICY" in result.errors
                else OutcomeStatus.NO_EXECUTOR_AVAILABLE
            )
            return UnifiedOutcome(
                status=status,
                execution=result,
                reason=result.summary or "executor unavailable",
                attempts=attempts,
                metadata=meta,
            )
        if result.status is not TaskResultStatus.COMPLETED:
            return UnifiedOutcome(
                status=OutcomeStatus.EXECUTION_FAILED,
                execution=result,
                reason="execution failed",
                attempts=attempts,
                metadata=meta,
            )
        if operational:
            if attempts < 1:
                return UnifiedOutcome(
                    status=OutcomeStatus.NO_EXECUTOR_AVAILABLE,
                    execution=result,
                    reason="operational task has no execution attempt",
                    attempts=attempts,
                    metadata=meta,
                )
            if (
                not isinstance(verification_payload, dict)
                or not verification_payload.get("performed")
                or not verification_payload.get("success")
            ):
                return UnifiedOutcome(
                    status=OutcomeStatus.VERIFICATION_FAILED,
                    execution=result,
                    verification=verification_payload,
                    reason="operational effect lacks successful structured verification",
                    attempts=attempts,
                    metadata=meta,
                )

        verification = self.verification(result) if self.verification else True
        if not verification:
            return UnifiedOutcome(
                status=OutcomeStatus.VERIFICATION_FAILED,
                execution=result,
                verification=verification,
                reason="verification failed",
                attempts=attempts,
                metadata=meta,
            )
        readiness = self.readiness(result) if self.readiness else True
        if not readiness:
            return UnifiedOutcome(
                status=OutcomeStatus.NOT_READY,
                execution=result,
                verification=verification,
                readiness=readiness,
                reason="readiness failed",
                attempts=attempts,
                metadata=meta,
            )
        finalization = self.finalizer(result) if self.finalizer else True
        if finalization is False:
            return UnifiedOutcome(
                status=OutcomeStatus.FINALIZATION_FAILED,
                execution=result,
                verification=verification,
                readiness=readiness,
                finalization=finalization,
                reason="finalization failed",
                attempts=attempts,
                metadata=meta,
            )
        outcome = UnifiedOutcome(
            status=OutcomeStatus.COMPLETED,
            execution=result,
            verification=verification_payload if operational else verification,
            readiness=readiness,
            finalization=finalization,
            attempts=attempts,
            metadata=meta,
        )
        if self.persist:
            self.persist(outcome)
        return outcome
