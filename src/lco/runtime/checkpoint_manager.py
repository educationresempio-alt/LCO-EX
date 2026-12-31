from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Any
from .project_state import ProjectSnapshot
from .decision_engine import RuntimeDecision

@dataclass(frozen=True)
class RuntimeCheckpoint:
    checkpoint_id: str
    project: ProjectSnapshot
    decision: RuntimeDecision
    backlog: tuple[dict[str, Any], ...]
    metrics: dict[str, Any]
    def as_dict(self) -> dict[str, Any]: return asdict(self)

class CheckpointManager:
    def create(self, checkpoint_id: str, project: ProjectSnapshot, decision: RuntimeDecision, backlog: tuple[dict[str, Any], ...], metrics: dict[str, Any]) -> RuntimeCheckpoint:
        return RuntimeCheckpoint(checkpoint_id, project, decision, backlog, metrics)
