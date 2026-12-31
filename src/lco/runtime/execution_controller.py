from __future__ import annotations
from dataclasses import dataclass
from .decision_engine import RuntimeDecision

@dataclass(frozen=True)
class ExecutionPlan:
    mode: str
    preview: str
    requires_consent: bool

class ExecutionController:
    def prepare(self, decision: RuntimeDecision) -> ExecutionPlan:
        if decision.mode != "LOCAL_PROPOSAL":
            return ExecutionPlan("HUMAN_REQUIRED", "", True)
        return ExecutionPlan("LOCAL", f"problem={decision.problem_id}; score={decision.score}", False)
