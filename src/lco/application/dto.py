"""Typed application-controller DTOs."""
from __future__ import annotations

from lco.core.execution import ApprovalScope
from lco.core.execution_core_models import ExecutionState
from lco.core.execution_result import TaskResultStatus
from lco.core.models import LCOModel


class CreateTaskInput(LCOModel):
    title: str
    description: str = ""
    mode: str = "ANALYSIS_ONLY"


class CreateTaskOutput(LCOModel):
    session_id: str
    state: ExecutionState


class StartTaskOutput(LCOModel):
    session_id: str
    status: TaskResultStatus
    summary: str = ""


class ApprovalInput(LCOModel):
    session_id: str
    approved: bool
    approved_by: str = ""
    comment: str = ""
    scope: ApprovalScope = ApprovalScope.PLAN


class CancelTaskInput(LCOModel):
    session_id: str
    reason: str = ""


class SessionStatusOutput(LCOModel):
    session_id: str
    state: ExecutionState
    result_status: TaskResultStatus | None = None
