from __future__ import annotations
from dataclasses import dataclass, asdict
from enum import StrEnum
from typing import Any


class FindingSeverity(StrEnum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class ReproductionRecipe:
    scenario: str
    action: str
    expected: str
    observed: str


@dataclass(frozen=True)
class SystemInvariant:
    invariant_id: str
    description: str


@dataclass(frozen=True)
class ValidationFinding:
    finding_id: str
    title: str
    severity: FindingSeverity
    evidence: tuple[str, ...]
    recipe: ReproductionRecipe
    status: str = "OPEN"
    requirement: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"severity": self.severity.value}
