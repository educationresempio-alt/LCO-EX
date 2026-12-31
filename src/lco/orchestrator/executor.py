# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-09 scheduler/executor boundary and TaskResult contract.

from __future__ import annotations

from collections.abc import Callable

from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest


class Executor:
    def execute(self, request: TaskRequest) -> TaskResult:
        raise NotImplementedError


class CallableExecutor(Executor):
    def __init__(self, handler: Callable[[TaskRequest], object]) -> None:
        self._handler = handler

    def execute(self, request: TaskRequest) -> TaskResult:
        try:
            output = self._handler(request)
        except Exception as exc:
            return TaskResult(
                task_id=request.task_id,
                status=TaskResultStatus.FAILED,
                summary="execution failed",
                errors=[str(exc)],
            )
        if isinstance(output, TaskResult):
            return output
        return TaskResult(
            task_id=request.task_id,
            status=TaskResultStatus.COMPLETED,
            summary="execution completed",
            output=output,
        )
