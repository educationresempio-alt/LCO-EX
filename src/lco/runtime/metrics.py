from __future__ import annotations
from dataclasses import asdict, dataclass

@dataclass
class RuntimeMetrics:
    cycles: int = 0
    decisions: int = 0
    ready_problems: int = 0
    blocked_problems: int = 0
    local_proposals: int = 0
    human_required: int = 0
    def as_dict(self): return asdict(self)
