from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class CompletionState(StrEnum):
    COMPLETE = "COMPLETE"
    PARTIAL = "PARTIAL"
    BLOCKED = "BLOCKED"
    NOT_VERIFIED = "NOT_VERIFIED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class CompletionGap:
    gap_id: str
    title: str
    domain: str
    state: CompletionState
    evidence: tuple[str, ...] = ()
    acceptance: str = ""


@dataclass(frozen=True)
class CompletionScore:
    domains: dict[str, CompletionState]
    gaps: tuple[CompletionGap, ...] = ()

    @property
    def stable(self) -> bool:
        return not any(value in {CompletionState.FAILED, CompletionState.BLOCKED} for value in self.domains.values())

    def as_dict(self) -> dict[str, Any]:
        return {"domains": {key: value.value for key, value in self.domains.items()}, "gaps": [asdict(item) | {"state": item.state.value} for item in self.gaps], "stable": self.stable}


@dataclass
class CompletionReport:
    score: CompletionScore
    cycles: int = 0
    status: str = "ANALYZED"
    history: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"score": self.score.as_dict(), "cycles": self.cycles, "status": self.status, "history": self.history}
