"""Human-gate policy shared by workflow templates and UI."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from .models import HumanGate


class GateDecision(StrEnum):
    AUTO_APPROVED = "AUTO_APPROVED"
    WAITING_USER = "WAITING_USER"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class GateResult:
    gate: HumanGate
    decision: GateDecision
    message: str


class HumanGatePolicy:
    """Explicit policy; REAL_ACTION can never be auto-approved."""

    def evaluate(self, gate: HumanGate | str, *, approved: bool = False, rejected: bool = False) -> GateResult:
        value = HumanGate(gate)
        if value is HumanGate.SAFE_AUTO:
            return GateResult(value, GateDecision.AUTO_APPROVED, "Azione sicura eseguita automaticamente")
        if value is HumanGate.BLOCKED:
            return GateResult(value, GateDecision.BLOCKED, "Azione bloccata dalla policy")
        if rejected:
            return GateResult(value, GateDecision.REJECTED, "Conferma rifiutata dall'utente")
        if approved:
            return GateResult(value, GateDecision.APPROVED, "Conferma esplicita registrata")
        return GateResult(value, GateDecision.WAITING_USER, "È richiesta una conferma esplicita")


__all__ = ["GateDecision", "GateResult", "HumanGatePolicy"]
