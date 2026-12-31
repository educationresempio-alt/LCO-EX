"""Scheduler state-machine and plan/queue consistency validation."""

from lco.core.exceptions import InvalidStateTransitionError
from lco.core.graph_models import ExecutionPlan
from lco.core.scheduler_models import QueueEntry, SchedulerState

TRANSITIONS = {
    SchedulerState.CREATED: {SchedulerState.INITIALIZED, SchedulerState.CANCELLED},
    SchedulerState.INITIALIZED: {SchedulerState.READY, SchedulerState.FAILED},
    SchedulerState.READY: {SchedulerState.RUNNING, SchedulerState.PAUSED, SchedulerState.CANCELLED},
    SchedulerState.RUNNING: {
        SchedulerState.READY,
        SchedulerState.PAUSED,
        SchedulerState.WAITING_RESOURCE,
        SchedulerState.WAITING_TASK,
        SchedulerState.STOPPED,
        SchedulerState.FAILED,
        SchedulerState.CANCELLED,
    },
    SchedulerState.PAUSED: {SchedulerState.READY, SchedulerState.CANCELLED},
    SchedulerState.WAITING_RESOURCE: {SchedulerState.READY, SchedulerState.CANCELLED},
    SchedulerState.WAITING_TASK: {
        SchedulerState.READY,
        SchedulerState.STOPPED,
        SchedulerState.CANCELLED,
    },
    SchedulerState.STOPPED: set(),
    SchedulerState.FAILED: set(),
    SchedulerState.CANCELLED: set(),
}


class SchedulerValidator:
    def transition(self, current: SchedulerState, target: SchedulerState) -> SchedulerState:
        if target not in TRANSITIONS[current]:
            raise InvalidStateTransitionError(
                f"Invalid scheduler transition: {current} -> {target}"
            )
        return target

    def validate_plan_queue(self, plan: ExecutionPlan, entries: list[QueueEntry]) -> None:
        ready = {item.node_id for item in plan.ready_items}
        queued = [entry.node_id for entry in entries]
        if len(queued) != len(set(queued)) or not set(queued) <= ready:
            raise ValueError("Ready queue is inconsistent with the execution plan")
