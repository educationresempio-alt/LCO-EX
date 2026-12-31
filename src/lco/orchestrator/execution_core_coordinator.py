"""Lifecycle coordinator that never invokes a concrete task executor."""

from lco.core.execution_core_models import ExecutionSession, ExecutionState

from .execution_lifecycle import ExecutionLifecycle


class ExecutionCoordinator:
    """Coordinate preparation states while remaining executor agnostic."""

    def __init__(self, lifecycle: ExecutionLifecycle) -> None:
        self._lifecycle = lifecycle

    def initialize(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.INITIALIZED)

    def ready(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.READY)

    def start(self, session: ExecutionSession) -> ExecutionSession:
        started = self._lifecycle.transition(session, ExecutionState.STARTED)
        return self._lifecycle.transition(started, ExecutionState.RUNNING)

    def wait(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.WAITING)

    def pause(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.PAUSED)

    def resume(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.RUNNING)

    def complete(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.COMPLETED)

    def fail(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.FAILED)

    def cancel(self, session: ExecutionSession) -> ExecutionSession:
        return self._lifecycle.transition(session, ExecutionState.CANCELLED)
