"""Application controller exposing Core Engine use cases."""

from pathlib import Path
from uuid import uuid4

from lco.core.execution import ApprovalDecision
from lco.core.models import ProjectReference, TaskRequest
from lco.orchestrator.core_engine import CoreEngine

from .dto import (
    ApprovalInput,
    CancelTaskInput,
    CreateTaskInput,
    CreateTaskOutput,
    SessionStatusOutput,
    StartTaskOutput,
)
from .services import AppController


class CoreAppController:
    def __init__(self, engine: CoreEngine, workspace: Path) -> None:
        self.engine = engine
        self.workspace = workspace

    def create_task(self, value: CreateTaskInput) -> CreateTaskOutput:
        request = TaskRequest(
            task_id=str(uuid4()),
            title=value.title,
            description=value.description,
            mode=value.mode,
            repository=ProjectReference(root_path=self.workspace, name=self.workspace.name),
        )
        session = self.engine.create_task(request)
        return CreateTaskOutput(session_id=session.session_id, state=session.state)

    def start_task(self, session_id: str) -> StartTaskOutput:
        result = self.engine.start_task(session_id)
        return StartTaskOutput(session_id=session_id, status=result.status, summary=result.summary)

    def approve_task(self, value: ApprovalInput) -> SessionStatusOutput:
        session = self.engine.approve_task(
            value.session_id,
            ApprovalDecision(
                approved=value.approved,
                approved_by=value.approved_by,
                comment=value.comment,
                scope=value.scope,
            ),
        )
        return self._status(session.session_id)

    def cancel_task(self, value: CancelTaskInput) -> SessionStatusOutput:
        self.engine.cancel_task(value.session_id, value.reason)
        return self._status(value.session_id)

    def resume_task(self, session_id: str) -> StartTaskOutput:
        result = self.engine.resume_task(session_id)
        return StartTaskOutput(session_id=session_id, status=result.status, summary=result.summary)

    def get_task_status(self, session_id: str) -> SessionStatusOutput:
        return self._status(session_id)

    def list_sessions(self) -> list[SessionStatusOutput]:
        return [self._status(session.session_id) for session in self.engine.sessions.list()]

    def _status(self, session_id: str) -> SessionStatusOutput:
        session = self.engine.get_status(session_id)
        return SessionStatusOutput(
            session_id=session.session_id,
            state=session.state,
            result_status=session.result.status if session.result else None,
        )


__all__ = ["AppController", "CoreAppController"]
