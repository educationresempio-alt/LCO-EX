from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


class WorkChainStopReason(str):
    EMPTY = "EMPTY"
    BUDGET = "BUDGET"
    BLOCKED = "BLOCKED"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


@dataclass(frozen=True)
class WorkChainPolicy:
    max_cycles: int = 20
    timeout_seconds: float = 300.0
    max_attempts: int = 4
    consent_persisted: bool = True

    def validate(self) -> "WorkChainPolicy":
        if self.max_cycles < 1 or self.timeout_seconds <= 0 or self.max_attempts < 1:
            raise ValueError("invalid work chain policy")
        return self


@dataclass
class WorkChainState:
    run_id: str
    status: str = "IDLE"
    cycle: int = 0
    current_problem: str | None = None
    stop_reason: str | None = None
    updated_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class WorkChainCheckpoint:
    state: dict[str, Any]
    audit_count: int
    created_at: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


@dataclass(frozen=True)
class WorkChainAudit:
    cycle: int
    problem_id: str
    status: str
    exit_code: int | None
    duration_ms: float
    files_changed: tuple[str, ...] = ()
