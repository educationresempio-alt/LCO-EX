"""Top-level deterministic problem selector."""
from __future__ import annotations

from dataclasses import dataclass

from .backlog import Backlog
from .priority_engine import PriorityEngine
from .roadmap_engine import RoadmapEngine
from .risk_engine import RiskEngine, RiskLevel


@dataclass(frozen=True)
class PlanningResult:
    selected_id: str | None
    ranked_ids: tuple[str, ...]
    risk: RiskLevel | None
    rationale: str


class EngineeringPlanner:
    def __init__(self) -> None:
        self.priority = PriorityEngine()
        self.risk = RiskEngine()
        self.roadmap = RoadmapEngine(self.priority)

    def select(self, backlog: Backlog) -> PlanningResult:
        plan = self.roadmap.plan(backlog)
        known_ids = {item.item_id for item in backlog.items}
        ranked = self.priority.rank(
            [
                backlog.get(item_id)
                for item_id in plan.ordered_ids
                if item_id in known_ids
                and backlog.get(item_id).status.value == "READY"
                and all(
                    dependency in known_ids
                    for dependency in backlog.get(item_id).dependencies
                )
            ]
        )
        if not ranked:
            return PlanningResult(None, (), None, "no READY problem with satisfied dependencies")
        selected = ranked[0]
        return PlanningResult(selected.item_id, tuple(item.item_id for item in ranked), self.risk.classify(selected), "highest deterministic value/risk-adjusted score")
