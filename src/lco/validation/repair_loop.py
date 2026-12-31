from __future__ import annotations
from dataclasses import dataclass
from .findings import ValidationFinding


@dataclass(frozen=True)
class RepairProposal:
    finding_id: str
    objective: str
    acceptance: tuple[str, ...]


@dataclass(frozen=True)
class RepairDecision:
    finding_id: str
    status: str
    reason: str


class RepairLoop:
    def __init__(self, max_attempts: int = 4):
        self.max_attempts = max_attempts

    def propose(self, finding: ValidationFinding) -> RepairProposal:
        return RepairProposal(
            finding.finding_id, finding.title, (finding.recipe.expected,)
        )

    def decide(self, finding: ValidationFinding, reproduced: bool) -> RepairDecision:
        return RepairDecision(
            finding.finding_id,
            "READY" if reproduced else "REJECTED",
            "reproduced evidence" if reproduced else "not reproducible",
        )
