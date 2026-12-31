"""Local preparation, verification and bounded collaboration simulation."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from time import monotonic
from typing import Callable, Protocol
import json
from pathlib import Path


class FlowStatus(str, Enum):
    PREPARED = "PREPARED"
    VERIFIED = "VERIFIED"
    PASSED = "PASSED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"


@dataclass(frozen=True)
class ContextPacket:
    summary: str
    evidence: tuple[str, ...]
    chars: int


@dataclass(frozen=True)
class ContextBudget:
    max_chars: int = 12000
    max_records: int = 20


class LocalContextBuilder:
    def __init__(self, budget: ContextBudget = ContextBudget()) -> None:
        self.budget = budget

    def build(self, objective: str, evidence: list[str]) -> ContextPacket:
        selected = tuple(item for item in evidence[: self.budget.max_records] if item.strip())
        summary = objective.strip()[: min(1000, self.budget.max_chars)]
        chars = len(summary) + sum(len(item) for item in selected)
        if chars > self.budget.max_chars:
            remaining = max(0, self.budget.max_chars - len(summary))
            selected = tuple(item[:remaining] for item in selected[:1])
            chars = len(summary) + sum(len(item) for item in selected)
        return ContextPacket(summary, selected, chars)


class Verifier(Protocol):
    def verify(self, packet: ContextPacket, result: str) -> bool: ...


class LocalVerifier:
    def __init__(self, acceptance: Callable[[str], bool] | None = None) -> None:
        self.acceptance = acceptance or (lambda result: bool(result.strip()))

    def verify(self, packet: ContextPacket, result: str) -> bool:
        return packet.chars >= 0 and self.acceptance(result)


@dataclass(frozen=True)
class AcceptanceReport:
    status: FlowStatus
    reason: str
    verified: bool


class AcceptanceGate:
    def evaluate(self, verified: bool, blocked: bool = False) -> AcceptanceReport:
        if blocked:
            return AcceptanceReport(FlowStatus.BLOCKED, "blocked by provider or policy", False)
        return AcceptanceReport(FlowStatus.PASSED if verified else FlowStatus.FAILED, "acceptance criteria met" if verified else "verification failed", verified)


@dataclass(frozen=True)
class CollaborationBudget:
    max_cycles: int = 2
    max_seconds: float = 60.0


@dataclass(frozen=True)
class CollaborationResult:
    status: FlowStatus
    cycles: int
    context_chars: int
    audit: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class SessionSnapshot:
    session_id: str
    status: FlowStatus
    cycles: int
    context_chars: int
    audit: tuple[str, ...]


class CollaborationSessionStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def save(self, snapshot: SessionSnapshot) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"session_id": snapshot.session_id, "status": snapshot.status.value, "cycles": snapshot.cycles, "context_chars": snapshot.context_chars, "audit": snapshot.audit}, sort_keys=True), encoding="utf-8")

    def load(self) -> SessionSnapshot:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        return SessionSnapshot(str(payload["session_id"]), FlowStatus(payload["status"]), int(payload["cycles"]), int(payload["context_chars"]), tuple(payload.get("audit", ())))


class StopController:
    def __init__(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


class CollaborationLoop:
    """Runs local preparation and an injected deterministic executor only."""
    def __init__(self, budget: CollaborationBudget = CollaborationBudget()) -> None:
        if budget.max_cycles < 1 or budget.max_seconds <= 0:
            raise ValueError("invalid collaboration budget")
        self.budget = budget

    def run(self, packet: ContextPacket, executor: Callable[[ContextPacket], str], verifier: Verifier, stop: StopController | None = None) -> CollaborationResult:
        started = monotonic()
        audit: list[str] = []
        for cycle in range(1, self.budget.max_cycles + 1):
            if stop is not None and stop.stopped:
                return CollaborationResult(FlowStatus.BLOCKED, cycle - 1, packet.chars, tuple(audit + ["stopped:human"]))
            if monotonic() - started > self.budget.max_seconds:
                return CollaborationResult(FlowStatus.BUDGET_EXHAUSTED, cycle - 1, packet.chars, tuple(audit))
            result = executor(packet)
            audit.append(f"cycle:{cycle}")
            if verifier.verify(packet, result):
                audit.append("verified:local")
                return CollaborationResult(FlowStatus.PASSED, cycle, packet.chars, tuple(audit))
        return CollaborationResult(FlowStatus.FAILED, self.budget.max_cycles, packet.chars, tuple(audit))
