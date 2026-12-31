# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: application/controller.py, execution lifecycle and validator contracts.

from __future__ import annotations

from uuid import uuid4

from lco.application.local_actions import action_metadata
from lco.core.execution_core_models import ExecutionSession, ExecutionState
from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest, utc_now

from .execution_lifecycle import ExecutionLifecycle


class _SessionStore:
    def __init__(self) -> None:
        self._items: dict[str, ExecutionSession] = {}

    def list(self) -> list[ExecutionSession]:
        return list(self._items.values())


class CoreEngine:
    def __init__(
        self,
        scheduler=None,
        executor=None,
        state_store=None,
        persistence=None,
        recovery=None,
        rollback=None,
        planner=None,
        verification=None,
        finalizer=None,
        readiness=None,
        outcome_pipeline=None,
    ) -> None:
        self.sessions = state_store or _SessionStore()
        self._lifecycle = ExecutionLifecycle()
        self.scheduler = scheduler
        self.executor = executor
        self.persistence = persistence
        self.recovery = recovery
        self.rollback = rollback
        self.planner = planner
        self.verification = verification
        self.finalizer = finalizer
        self.readiness = readiness
        self.outcome_pipeline = outcome_pipeline

    def _save(self, session: ExecutionSession) -> None:
        if hasattr(self.sessions, "save"):
            self.sessions.save(session)
        else:
            self.sessions._items[session.session_id] = session
        if self.persistence:
            self.persistence.save(
                f"session-{session.session_id}", session.model_dump(mode="json")
            )

    def create_task(self, request: TaskRequest) -> ExecutionSession:
        request = self._govern_request(request)
        task_id = request.task_id or str(uuid4())
        now = utc_now()
        session = ExecutionSession(
            session_id=str(uuid4()),
            workflow_id=getattr(request, "workflow_id", ""),
            task_id=task_id,
            execution_id=str(uuid4()),
            created_at=now,
            updated_at=now,
            metadata={**request.metadata, "_request": request.model_dump(mode="json")},
            correlation_id=str(uuid4()),
        )
        if self.planner:
            plan = self.planner.create_plan(request)
            self.planner.validate(plan)
            session.metadata["_plan"] = plan.model_dump(mode="json")
        self._save(session)
        return session

    @staticmethod
    def _govern_request(request: TaskRequest) -> TaskRequest:
        """Classify unannotated requests before any scheduler or finalizer sees them."""
        if "intent_class" in request.metadata:
            return request
        requested_handler = str(request.metadata.get("handler", "echo"))
        metadata = {**request.metadata, **action_metadata(request.title, requested_handler)}
        return request.model_copy(update={"metadata": metadata})

    def get_status(self, session_id: str) -> ExecutionSession:
        if hasattr(self.sessions, "load"):
            return self.sessions.load(session_id)
        return self.sessions._items[session_id]

    def start_task(self, session_id: str) -> TaskResult:
        session = self.get_status(session_id)
        if self.scheduler is None:
            return self._unavailable(session)

        request = TaskRequest.model_validate(
            session.metadata.get(
                "_request", {"task_id": session.task_id, "title": session.task_id}
            )
        )
        intent_class = str(request.metadata.get("intent_class", ""))
        selected_handler = str(request.metadata.get("handler", ""))
        if intent_class in {"WRITE_ACTION", "DESTRUCTIVE_ACTION"} and selected_handler in {
            "",
            "echo",
            "none",
            "null",
            "simulation",
        }:
            result = TaskResult(
                task_id=session.task_id,
                status=TaskResultStatus.UNAVAILABLE,
                summary="echo cannot execute an operational action",
                output={
                    "intent_class": intent_class,
                    "executor": "echo",
                    "attempts": 0,
                    "effect_applied": False,
                    "verification": {"performed": False, "success": False},
                    "policy_decision": "INVALID_EXECUTOR_FOR_ACTION",
                },
                errors=["INVALID_EXECUTOR_FOR_ACTION"],
            )
        else:
            result = self.scheduler.submit(request)

        final_state = (
            ExecutionState.COMPLETED
            if result.status is TaskResultStatus.COMPLETED
            else ExecutionState.FAILED
        )
        self._save(
            session.model_copy(update={"state": final_state, "updated_at": utc_now()})
        )
        if self.persistence:
            self.persistence.save(
                f"result-{session.session_id}", result.model_dump(mode="json")
            )
        if self.outcome_pipeline is not None:
            output = result.output if isinstance(result.output, dict) else {}
            outcome = self.outcome_pipeline.process(
                result,
                {
                    "session_id": session.session_id,
                    "intent_class": intent_class,
                    "executor_selected": selected_handler,
                    "attempts": output.get("attempts", 0),
                },
            )
            if self.persistence:
                self.persistence.save(
                    f"outcome-{session.session_id}", outcome.model_dump(mode="json")
                )
            accepted = {"COMPLETED", "COMPLETED_NO_ACTION", "PLANNED"}
            if outcome.status.value not in accepted:
                self._save(
                    session.model_copy(
                        update={"state": ExecutionState.FAILED, "updated_at": utc_now()}
                    )
                )
                return TaskResult(
                    task_id=session.task_id,
                    status=(
                        result.status
                        if result.status is not TaskResultStatus.COMPLETED
                        else TaskResultStatus.FAILED
                    ),
                    summary=outcome.reason,
                    output=result.output,
                    errors=[outcome.reason],
                    verification=result.verification,
                )
            return result

        if final_state is ExecutionState.COMPLETED and self.verification is not None:
            if not self.verification(result):
                self._save(
                    session.model_copy(
                        update={"state": ExecutionState.FAILED, "updated_at": utc_now()}
                    )
                )
                return TaskResult(
                    task_id=session.task_id,
                    status=TaskResultStatus.FAILED,
                    summary="verification failed",
                    errors=["verification gate failed"],
                )
        if (
            final_state is ExecutionState.COMPLETED
            and self.readiness is not None
            and not self.readiness(result)
        ):
            self._save(
                session.model_copy(
                    update={"state": ExecutionState.FAILED, "updated_at": utc_now()}
                )
            )
            return TaskResult(
                task_id=session.task_id,
                status=TaskResultStatus.FAILED,
                summary="finalization not ready",
                errors=["readiness gate failed"],
            )
        if final_state is ExecutionState.COMPLETED and self.finalizer is not None:
            self.finalizer(result)
        return result

    def _unavailable(self, session: ExecutionSession) -> TaskResult:
        self._save(
            session.model_copy(
                update={"state": ExecutionState.FAILED, "updated_at": utc_now()}
            )
        )
        result = TaskResult(
            task_id=session.task_id,
            status=TaskResultStatus.UNAVAILABLE,
            summary="execution subsystem unavailable",
            errors=["CoreEngine has no executor implementation"],
        )
        if self.persistence:
            self.persistence.save(
                f"result-{session.session_id}", result.model_dump(mode="json")
            )
        return result

    def resume_task(self, session_id: str) -> TaskResult:
        return self.start_task(session_id)

    def cancel_task(self, session_id: str, reason: str | None = None) -> ExecutionSession:
        session = self.get_status(session_id)
        updated = self._lifecycle.transition(session, ExecutionState.CANCELLED)
        self._save(updated)
        return updated

    def recover_sessions(self):
        sessions = self.sessions.list() if hasattr(self.sessions, "list") else []
        if self.recovery:
            return self.recovery.interrupted(sessions)
        return [
            item
            for item in sessions
            if item.state in {ExecutionState.STARTED, ExecutionState.RUNNING}
        ]

    def rollback_task(self, session_id, actions=None):
        if self.rollback is None or not actions:
            return None
        return self.rollback.rollback(actions)

    def approve_task(self, session_id, approval):
        return self.get_status(session_id)
