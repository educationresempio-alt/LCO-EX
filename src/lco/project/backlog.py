"""Typed, serializable live backlog; deliberately side-effect free."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class BacklogStatus(StrEnum):
    READY = "READY"
    BLOCKED = "BLOCKED"
    IN_PROGRESS = "IN_PROGRESS"
    DONE = "DONE"
    HUMAN_REQUIRED = "HUMAN_REQUIRED"


@dataclass(frozen=True)
class BacklogItem:
    item_id: str
    problem: str
    product_value: float
    technical_value: float
    risk: float
    priority: float
    dependencies: tuple[str, ...] = ()
    estimated_cost: float = 0.0
    estimated_minutes: float = 0.0
    impact: float = 0.0
    status: BacklogStatus = BacklogStatus.READY
    evidence: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.item_id.strip() or not self.problem.strip():
            raise ValueError("backlog item requires an id and problem")
        for value in (self.product_value, self.technical_value, self.risk, self.priority, self.impact):
            if not 0 <= value <= 100:
                raise ValueError("backlog scores must be between 0 and 100")
        if self.estimated_cost < 0 or self.estimated_minutes < 0:
            raise ValueError("estimates cannot be negative")

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["status"] = self.status.value
        return value


@dataclass
class Backlog:
    items: list[BacklogItem] = field(default_factory=list)

    def add(self, item: BacklogItem) -> None:
        if any(existing.item_id == item.item_id for existing in self.items):
            raise ValueError(f"duplicate backlog id: {item.item_id}")
        self.items.append(item)

    def get(self, item_id: str) -> BacklogItem:
        for item in self.items:
            if item.item_id == item_id:
                return item
        raise KeyError(item_id)

    def ready(self) -> list[BacklogItem]:
        return [item for item in self.items if item.status is BacklogStatus.READY]

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": "1", "items": [item.to_dict() for item in self.items]}
