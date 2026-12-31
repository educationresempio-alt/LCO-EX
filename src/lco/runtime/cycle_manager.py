from __future__ import annotations
from dataclasses import dataclass
from .decision_engine import RuntimeDecision

@dataclass(frozen=True)
class RuntimeCycle:
    cycle_id: str
    state: str
    decision: RuntimeDecision

class CycleManager:
    def start(self, cycle_id: str, decision: RuntimeDecision) -> RuntimeCycle: return RuntimeCycle(cycle_id, "PROPOSED", decision)
