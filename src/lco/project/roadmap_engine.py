"""Derives a minimal, dependency-ordered plan from the live backlog."""
from __future__ import annotations

from dataclasses import dataclass

from .backlog import Backlog
from .dependency_graph import DependencyGraph
from .priority_engine import PriorityEngine


@dataclass(frozen=True)
class RoadmapPlan:
    ordered_ids: tuple[str, ...]
    selected_id: str | None


class RoadmapEngine:
    def __init__(self, priority: PriorityEngine | None = None) -> None:
        self.priority = priority or PriorityEngine()

    def plan(self, backlog: Backlog) -> RoadmapPlan:
        graph = DependencyGraph()
        for item in backlog.items:
            graph.add(item.item_id, item.dependencies)
        order = graph.topological_order()
        known_ids = {item.item_id for item in backlog.items}
        # A missing dependency is an evidence-level blocker, not a graph node
        # that should be returned as a selectable backlog item.
        ready = {
            item.item_id
            for item in backlog.ready()
            if all(dependency in known_ids for dependency in item.dependencies)
        }
        ranked = self.priority.rank([backlog.get(item_id) for item_id in order if item_id in ready])
        return RoadmapPlan(order, ranked[0].item_id if ranked else None)
