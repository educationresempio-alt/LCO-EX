"""Safe engineering cycle records; never executes generated commands."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from collections import deque
from collections.abc import Callable

from .backlog import Backlog, BacklogItem
from .planner import EngineeringPlanner, PlanningResult


@dataclass(frozen=True)
class EngineeringCycle:
    cycle_id: str
    created_at: str
    planning: PlanningResult
    command: str


@dataclass(frozen=True)
class EngineeringExecution:
    task_id: str
    status: str
    result: str
    planning: PlanningResult


class ContinuousEngineering:
    def __init__(self, planner: EngineeringPlanner | None = None) -> None:
        self.planner = planner or EngineeringPlanner()
        self._queue: deque[tuple[BacklogItem, PlanningResult]] = deque()

    def plan_cycle(self, backlog: Backlog, cycle_id: str) -> EngineeringCycle:
        result = self.planner.select(backlog)
        command = f"LCO problem cycle {result.selected_id or 'NONE'}: inspect evidence, implement safely, test, and stop on blocker."
        return EngineeringCycle(cycle_id, datetime.now(timezone.utc).isoformat(), result, command)

    def queue_next(self, backlog: Backlog) -> PlanningResult:
        """Select one READY item and enqueue the concrete task for execution."""
        result = self.planner.select(backlog)
        if result.selected_id is not None:
            self._queue.append((backlog.get(result.selected_id), result))
        return result

    def execute_next(self, executor: Callable[[BacklogItem], str]) -> EngineeringExecution | None:
        """Execute exactly one queued task through an injected governed executor."""
        if not self._queue:
            return None
        item, planning = self._queue.popleft()
        try:
            result = executor(item)
        except Exception as exc:  # execution errors become a controlled outcome
            return EngineeringExecution(item.item_id, "FAILED", str(exc), planning)
        return EngineeringExecution(item.item_id, "COMPLETED", str(result), planning)

    def queue_size(self) -> int:
        return len(self._queue)
