"""Read-only architecture assessment from explicit evidence."""
from __future__ import annotations

from dataclasses import dataclass

from .backlog import Backlog


@dataclass(frozen=True)
class ArchitectureAssessment:
    ready_count: int
    blocked_count: int
    human_required_count: int
    highest_value_problem: str | None


class ArchitectureEngine:
    def assess(self, backlog: Backlog) -> ArchitectureAssessment:
        ready = backlog.ready()
        best = max(ready, key=lambda item: (item.impact, item.item_id), default=None)
        return ArchitectureAssessment(
            len(ready),
            sum(item.status.value == "BLOCKED" for item in backlog.items),
            sum(item.status.value == "HUMAN_REQUIRED" for item in backlog.items),
            best.item_id if best else None,
        )
