"""Risk classification for problem-driven engineering decisions."""
from __future__ import annotations

from enum import StrEnum

from .backlog import BacklogItem


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    BLOCKED = "BLOCKED"


class RiskEngine:
    def classify(self, item: BacklogItem) -> RiskLevel:
        if item.status.value == "BLOCKED":
            return RiskLevel.BLOCKED
        if item.risk >= 70:
            return RiskLevel.HIGH
        if item.risk >= 35:
            return RiskLevel.MEDIUM
        return RiskLevel.LOW
