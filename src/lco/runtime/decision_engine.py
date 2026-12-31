from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Any
from .backlog_engine import Problem
from .priority_engine import RuntimePriorityEngine

@dataclass(frozen=True)
class RuntimeDecision:
    decision_id: str
    problem_id: str | None
    mode: str
    reason: str
    score: float
    payload_preview: str = ""
    consent_required: bool = True
    def as_dict(self) -> dict[str, Any]: return asdict(self)

class RuntimeDecisionEngine:
    def choose(self, problems: list[Problem], decision_id: str) -> RuntimeDecision:
        candidates = [p for p in problems if p.status == "READY"]
        if not candidates:
            return RuntimeDecision(decision_id, None, "HUMAN_REQUIRED", "no READY problem", 0.0)
        chosen = RuntimePriorityEngine().rank(candidates)[0]
        score = RuntimePriorityEngine().score(chosen)
        return RuntimeDecision(decision_id, chosen.problem_id, "LOCAL_PROPOSAL", "highest risk-adjusted evidenced score", score, consent_required=False)
