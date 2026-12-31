# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-14 unified outcome contract.

from enum import StrEnum
from typing import Any

from pydantic import Field

from .models import LCOModel


class OutcomeStatus(StrEnum):
    COMPLETED = "COMPLETED"
    COMPLETED_NO_ACTION = "COMPLETED_NO_ACTION"
    PLANNED = "PLANNED"
    NO_EXECUTOR_AVAILABLE = "NO_EXECUTOR_AVAILABLE"
    BLOCKED_POLICY = "BLOCKED_POLICY"
    EXECUTION_FAILED = "EXECUTION_FAILED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    NOT_READY = "NOT_READY"
    FINALIZATION_FAILED = "FINALIZATION_FAILED"
    PERSISTENCE_FAILED = "PERSISTENCE_FAILED"
    CANCELLED = "CANCELLED"
    UNAVAILABLE = "UNAVAILABLE"


class UnifiedOutcome(LCOModel):
    status: OutcomeStatus
    execution: Any = None
    verification: Any = None
    readiness: Any = None
    finalization: Any = None
    reason: str = ""
    attempts: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
