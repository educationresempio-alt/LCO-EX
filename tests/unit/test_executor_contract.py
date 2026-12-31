import pytest

from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest
from lco.orchestrator.executor import CallableExecutor, Executor


def request() -> TaskRequest:
    return TaskRequest(task_id="task-1", title="demo")


def test_base_executor_declares_required_contract() -> None:
    with pytest.raises(NotImplementedError):
        Executor().execute(request())


def test_callable_executor_wraps_plain_handler_output() -> None:
    result = CallableExecutor(lambda task: {"task_id": task.task_id}).execute(request())

    assert result.task_id == "task-1"
    assert result.status is TaskResultStatus.COMPLETED
    assert result.summary == "execution completed"
    assert result.output == {"task_id": "task-1"}


def test_callable_executor_preserves_typed_task_result() -> None:
    expected = TaskResult(
        task_id="task-1",
        status=TaskResultStatus.FAILED,
        summary="handler rejected task",
        errors=["rejected"],
    )

    result = CallableExecutor(lambda _: expected).execute(request())

    assert result is expected


def test_callable_executor_converts_handler_exception_to_failed_result() -> None:
    def handler(_: TaskRequest) -> object:
        raise ValueError("invalid input")

    result = CallableExecutor(handler).execute(request())

    assert result.task_id == "task-1"
    assert result.status is TaskResultStatus.FAILED
    assert result.summary == "execution failed"
    assert result.errors == ["invalid input"]
