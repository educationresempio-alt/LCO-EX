"""Deterministic backlog ranking."""
from __future__ import annotations

from .backlog import BacklogItem


class PriorityEngine:
    def score(self, item: BacklogItem) -> float:
        value = (item.product_value * 0.30 + item.technical_value * 0.25 + item.impact * 0.25 + item.priority * 0.20)
        return round(value * (1.0 - item.risk / 200.0), 4)

    def rank(self, items: list[BacklogItem]) -> list[BacklogItem]:
        return sorted(items, key=lambda item: (-self.score(item), item.estimated_cost, item.item_id))
