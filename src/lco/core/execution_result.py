# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: application controller and CoreEngine contract analysis.

from enum import StrEnum
from typing import Any

from pydantic import Field

from .models import LCOModel


class TaskResultStatus(StrEnum):
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    UNAVAILABLE = "UNAVAILABLE"
    PLANNED = "PLANNED"


class TaskResult(LCOModel):
    task_id: str
    status: TaskResultStatus
    summary: str = ""
    output: Any = None
    errors: list[str] = Field(default_factory=list)
    verification: dict[str, Any] = Field(default_factory=dict)
