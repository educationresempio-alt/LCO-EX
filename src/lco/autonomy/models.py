"""Typed, persistent contracts for autonomous LCO tasks.

The autonomous layer is deliberately a thin contract above the certified
workflow/run stores.  It records *why* a task was routed and *which* strategy
was used without introducing a second executor or verifier.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


def _now() -> str:
    return datetime.now(UTC).isoformat()


class AutonomousTaskStatus(StrEnum):
    INTAKE = "INTAKE"
    ANALYZING = "ANALYZING"
    PLANNING = "PLANNING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_TOOL = "WAITING_TOOL"
    WAITING_USER = "WAITING_USER"
    VERIFYING = "VERIFYING"
    SWITCHING_STRATEGY = "SWITCHING_STRATEGY"
    PAUSED = "PAUSED"
    INTERRUPTED = "INTERRUPTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SAFE_ABORT = "SAFE_ABORT"
    ROLLED_BACK = "ROLLED_BACK"


@dataclass(frozen=True)
class StrategySwitch:
    """An auditable change from one tool/provider strategy to another."""

    reason: str
    previous: str
    selected: str
    provider: str = ""
    model: str = ""
    tool: str = ""
    result: str = ""
    at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, str]:
        return {
            "event": "STRATEGY_SWITCHED",
            "reason": self.reason,
            "previous": self.previous,
            "selected": self.selected,
            "provider": self.provider,
            "model": self.model,
            "tool": self.tool,
            "result": self.result,
            "at": self.at,
        }


@dataclass(frozen=True)
class AutonomousEvidence:
    kind: str
    value: str
    verified: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)
    at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "value": self.value,
            "verified": self.verified,
            "metadata": dict(self.metadata),
            "at": self.at,
        }


@dataclass
class AutonomousTask:
    """A durable task contract; execution remains delegated to WorkflowEngine."""

    task_id: str
    objective: str
    normalized_objective: str
    intent: str = "general"
    task_type: str = "GENERAL"
    selected_agent: str = ""
    provider: str = ""
    model: str = ""
    inputs: dict[str, Any] = field(default_factory=dict)
    capabilities: tuple[str, ...] = ()
    generated_workflow_id: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    selected_tools: tuple[str, ...] = ()
    tool_strategy: str = "AUTO"
    authorization_mode: str = "SAFE_AUTO"
    human_gates: tuple[str, ...] = ()
    status: AutonomousTaskStatus = AutonomousTaskStatus.INTAKE
    progress: float = 0.0
    retry_count: int = 0
    max_retries: int = 2
    timeout_seconds: float = 900.0
    max_steps: int = 32
    max_tool_calls: int = 64
    checkpoint: str = ""
    evidence: list[AutonomousEvidence] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    strategy_switches: list[StrategySwitch] = field(default_factory=list)
    run_id: str = ""
    child_pids: tuple[int, ...] = ()
    recovery_state: str = ""
    created_at: str = field(default_factory=_now)
    started_at: str = ""
    updated_at: str = field(default_factory=_now)
    completed_at: str = ""
    result: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> "AutonomousTask":
        if not self.task_id.strip() or not self.objective.strip():
            raise ValueError("task_id and objective are required")
        if self.max_retries < 0 or self.max_steps < 1 or self.max_tool_calls < 1:
            raise ValueError("task budgets are invalid")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if not 0.0 <= self.progress <= 1.0:
            raise ValueError("progress must be between zero and one")
        if len(self.steps) > self.max_steps:
            raise ValueError("task exceeds max_steps")
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "objective": self.objective,
            "normalized_objective": self.normalized_objective,
            "intent": self.intent,
            "task_type": self.task_type,
            "selected_agent": self.selected_agent,
            "provider": self.provider,
            "model": self.model,
            "inputs": dict(self.inputs),
            "capabilities": list(self.capabilities),
            "generated_workflow_id": self.generated_workflow_id,
            "steps": list(self.steps),
            "selected_tools": list(self.selected_tools),
            "tool_strategy": self.tool_strategy,
            "authorization_mode": self.authorization_mode,
            "human_gates": list(self.human_gates),
            "status": self.status.value,
            "progress": self.progress,
            "retry_count": self.retry_count,
            "max_retries": self.max_retries,
            "timeout_seconds": self.timeout_seconds,
            "max_steps": self.max_steps,
            "max_tool_calls": self.max_tool_calls,
            "checkpoint": self.checkpoint,
            "evidence": [item.as_dict() for item in self.evidence],
            "artifacts": list(self.artifacts),
            "errors": list(self.errors),
            "strategy_switches": [item.as_dict() for item in self.strategy_switches],
            "run_id": self.run_id,
            "child_pids": list(self.child_pids),
            "recovery_state": self.recovery_state,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "updated_at": self.updated_at,
            "completed_at": self.completed_at,
            "result": dict(self.result),
        }

    def canonical_json(self) -> str:
        """Stable serialization for audit/checkpoint comparisons."""

        return json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AutonomousTask":
        evidence = raw.get("evidence", ())
        switches = raw.get("strategy_switches", ())
        task = cls(
            task_id=str(raw.get("task_id", "")),
            objective=str(raw.get("objective", "")),
            normalized_objective=str(raw.get("normalized_objective", raw.get("objective", ""))),
            intent=str(raw.get("intent", "general")),
            task_type=str(raw.get("task_type", "GENERAL")),
            selected_agent=str(raw.get("selected_agent", "")),
            provider=str(raw.get("provider", "")),
            model=str(raw.get("model", "")),
            inputs=dict(raw.get("inputs", {})) if isinstance(raw.get("inputs", {}), dict) else {},
            capabilities=tuple(str(item) for item in raw.get("capabilities", ()) if isinstance(item, (str, int))),
            generated_workflow_id=str(raw.get("generated_workflow_id", "")),
            steps=[item for item in raw.get("steps", ()) if isinstance(item, dict)],
            selected_tools=tuple(str(item) for item in raw.get("selected_tools", ()) if isinstance(item, (str, int))),
            tool_strategy=str(raw.get("tool_strategy", "AUTO")),
            authorization_mode=str(raw.get("authorization_mode", "SAFE_AUTO")),
            human_gates=tuple(str(item) for item in raw.get("human_gates", ()) if isinstance(item, (str, int))),
            status=AutonomousTaskStatus(str(raw.get("status", AutonomousTaskStatus.INTAKE.value))),
            progress=float(raw.get("progress", 0.0)),
            retry_count=int(raw.get("retry_count", 0)),
            max_retries=int(raw.get("max_retries", 2)),
            timeout_seconds=float(raw.get("timeout_seconds", 900.0)),
            max_steps=int(raw.get("max_steps", 32)),
            max_tool_calls=int(raw.get("max_tool_calls", 64)),
            checkpoint=str(raw.get("checkpoint", "")),
            evidence=[AutonomousEvidence(str(item.get("kind", "")), str(item.get("value", "")), bool(item.get("verified", False)), dict(item.get("metadata", {})) if isinstance(item.get("metadata", {}), dict) else {}, str(item.get("at", ""))) for item in evidence if isinstance(item, dict)],
            artifacts=[str(item) for item in raw.get("artifacts", ())],
            errors=[str(item) for item in raw.get("errors", ())],
            strategy_switches=[StrategySwitch(str(item.get("reason", "")), str(item.get("previous", "")), str(item.get("selected", "")), str(item.get("provider", "")), str(item.get("model", "")), str(item.get("tool", "")), str(item.get("result", "")), str(item.get("at", ""))) for item in switches if isinstance(item, dict)],
            run_id=str(raw.get("run_id", "")),
            child_pids=tuple(int(item) for item in raw.get("child_pids", ()) if isinstance(item, (int, str)) and str(item).isdigit()),
            recovery_state=str(raw.get("recovery_state", "")),
            created_at=str(raw.get("created_at", "")),
            started_at=str(raw.get("started_at", "")),
            updated_at=str(raw.get("updated_at", "")),
            completed_at=str(raw.get("completed_at", "")),
            result=dict(raw.get("result", {})) if isinstance(raw.get("result", {}), dict) else {},
        )
        return task.validate()


__all__ = ["AutonomousEvidence", "AutonomousTask", "AutonomousTaskStatus", "StrategySwitch"]
