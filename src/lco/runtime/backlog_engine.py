from __future__ import annotations
from dataclasses import dataclass
from typing import Any

@dataclass(frozen=True)
class Problem:
    problem_id: str
    title: str
    product_value: float
    architecture_value: float
    technical_debt: float
    risk: float
    dependencies: tuple[str, ...] = ()
    estimated_cost: float = 0.0
    estimated_minutes: float = 0.0
    probability: float = 1.0
    status: str = "READY"
    evidence: tuple[str, ...] = ()

    def validate(self) -> "Problem":
        if not self.problem_id or not self.title:
            raise ValueError("problem id/title required")
        for value in (self.product_value, self.architecture_value, self.technical_debt, self.risk, self.probability):
            if not 0 <= value <= 100:
                raise ValueError("problem score outside range")
        return self

    def as_dict(self) -> dict[str, Any]: return {**self.__dict__, "dependencies": list(self.dependencies), "evidence": list(self.evidence)}

@dataclass(frozen=True)
class ReadyTask:
    problem_id: str
    objective: str
    acceptance: tuple[str, ...] = ()

@dataclass(frozen=True)
class BlockedTask:
    problem_id: str
    reason: str

@dataclass(frozen=True)
class CompletedTask:
    problem_id: str
    result: str
