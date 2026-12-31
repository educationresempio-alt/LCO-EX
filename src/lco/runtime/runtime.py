from __future__ import annotations
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4
from .backlog_engine import Problem
from .checkpoint_manager import CheckpointManager
from .decision_engine import RuntimeDecisionEngine
from .dependency_engine import RuntimeDependencyEngine
from .execution_controller import ExecutionController
from .metrics import RuntimeMetrics
from .project_state import ProjectSnapshot
from .runtime_persistence import RuntimePersistence

@dataclass(frozen=True)
class RuntimeConfig:
    state_dir: Path = Path(".lco-state") / "runtime"
    max_cycle_count: int = 1

class LcoRuntime:
    def __init__(self, config: RuntimeConfig | None = None) -> None:
        self.config = config or RuntimeConfig()
        self.persistence = RuntimePersistence(self.config.state_dir)
        self.decisions = RuntimeDecisionEngine()
        self.dependencies = RuntimeDependencyEngine()
        self.controller = ExecutionController()
        self.checkpoints = CheckpointManager()
        self.metrics = RuntimeMetrics()

    def evaluate(self, problems: list[Problem], project: ProjectSnapshot) -> dict[str, object]:
        if self.metrics.cycles >= self.config.max_cycle_count:
            raise RuntimeError("runtime cycle budget exhausted")
        self.dependencies.order(problems)
        decision = self.decisions.choose(problems, str(uuid4()))
        self.metrics.cycles += 1
        self.metrics.decisions += 1
        self.metrics.ready_problems = sum(p.status == "READY" for p in problems)
        self.metrics.blocked_problems = sum(p.status == "BLOCKED" for p in problems)
        self.metrics.local_proposals += decision.mode == "LOCAL_PROPOSAL"
        self.metrics.human_required += decision.mode == "HUMAN_REQUIRED"
        checkpoint = self.checkpoints.create(str(uuid4()), project, decision, tuple(p.as_dict() for p in problems), self.metrics.as_dict())
        payload = checkpoint.as_dict() | {"execution": asdict(self.controller.prepare(decision))}
        self.persistence.save("runtime_checkpoint.json", payload)
        self.persistence.save("runtime_state.json", {"status": "PROPOSED", "cycle_count": self.metrics.cycles, "decision_id": decision.decision_id})
        self.persistence.save("runtime_history.json", {"events": [{"type": "RuntimeCheckpointCreated", "checkpoint_id": checkpoint.checkpoint_id}]})
        self.persistence.save("runtime_metrics.json", self.metrics.as_dict())
        self.persistence.save("runtime_backlog.json", {"problems": [p.as_dict() for p in problems]})
        return payload

    def status(self) -> dict[str, object]:
        try:
            return self.persistence.load("runtime_checkpoint.json")
        except FileNotFoundError:
            return {"status": "EMPTY", "metrics": self.metrics.as_dict()}
