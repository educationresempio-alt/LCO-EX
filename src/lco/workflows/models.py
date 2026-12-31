"""Typed contracts for governed, resumable LCO workflows."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


def _as_dict(value: object) -> dict[str, Any]:
    return {str(key): item for key, item in value.items()} if isinstance(value, dict) else {}


def _as_items(value: object) -> tuple[object, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else ()


def _as_int(value: object, default: int) -> int:
    return int(value) if isinstance(value, (int, float, str)) else default


def _as_float(value: object, default: float) -> float:
    return float(value) if isinstance(value, (int, float, str)) else default


class WorkflowStatus(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_USER = "WAITING_USER"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"
    SKIPPED = "SKIPPED"
    ROLLED_BACK = "ROLLED_BACK"


class StepStatus(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    WAITING_USER = "WAITING_USER"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    STOPPED = "STOPPED"
    SKIPPED = "SKIPPED"
    ROLLED_BACK = "ROLLED_BACK"


class HumanGate(StrEnum):
    SAFE_AUTO = "SAFE_AUTO"
    CONFIRM_REQUIRED = "CONFIRM_REQUIRED"
    REAL_ACTION = "REAL_ACTION"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 1
    backoff_seconds: float = 0.0

    def validate(self) -> "RetryPolicy":
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least one")
        if self.backoff_seconds < 0:
            raise ValueError("backoff_seconds must be non-negative")
        return self

    def as_dict(self) -> dict[str, object]:
        return {"max_attempts": self.max_attempts, "backoff_seconds": self.backoff_seconds}


@dataclass
class WorkflowStep:
    step_id: str
    name: str
    type: str
    status: StepStatus = StepStatus.PENDING
    input: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] = field(default_factory=dict)
    tool: str = ""
    depends_on: tuple[str, ...] = ()
    gate: HumanGate = HumanGate.SAFE_AUTO
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    retry_count: int = 0
    started_at: str = ""
    completed_at: str = ""
    error: str = ""
    condition: str = ""

    def validate(self) -> "WorkflowStep":
        if not self.step_id.strip() or not self.name.strip() or not self.type.strip():
            raise ValueError("workflow step id, name and type are required")
        self.retry_policy.validate()
        return self

    def as_dict(self) -> dict[str, object]:
        return {
            "step_id": self.step_id,
            "name": self.name,
            "type": self.type,
            "status": self.status.value,
            "input": self.input,
            "output": self.output,
            "tool": self.tool,
            "depends_on": list(self.depends_on),
            "gate": self.gate.value,
            "retry_policy": self.retry_policy.as_dict(),
            "retry_count": self.retry_count,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "error": self.error,
            "condition": self.condition,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "WorkflowStep":
        retry = raw.get("retry_policy", {})
        retry_values = retry if isinstance(retry, dict) else {}
        depends = raw.get("depends_on", ())
        return cls(
            step_id=str(raw.get("step_id", "")),
            name=str(raw.get("name", "")),
            type=str(raw.get("type", "")),
            status=StepStatus(str(raw.get("status", StepStatus.PENDING.value))),
            input=_as_dict(raw.get("input", {})),
            output=_as_dict(raw.get("output", {})),
            tool=str(raw.get("tool", "")),
            depends_on=tuple(str(item) for item in _as_items(depends)),
            gate=HumanGate(str(raw.get("gate", HumanGate.SAFE_AUTO.value))),
            retry_policy=RetryPolicy(
                _as_int(retry_values.get("max_attempts", 1), 1),
                _as_float(retry_values.get("backoff_seconds", 0.0), 0.0),
            ),
            retry_count=_as_int(raw.get("retry_count", 0), 0),
            started_at=str(raw.get("started_at", "")),
            completed_at=str(raw.get("completed_at", "")),
            error=str(raw.get("error", "")),
            condition=str(raw.get("condition", "")),
        )


@dataclass(frozen=True)
class WorkflowDefinition:
    workflow_id: str
    name: str
    description: str
    version: str
    agent_id: str
    input_schema: dict[str, object] = field(default_factory=dict)
    steps: tuple[WorkflowStep, ...] = ()
    tool_requirements: tuple[str, ...] = ()
    human_gates: tuple[HumanGate, ...] = ()
    verifier: str = "outputs_exist"
    artifact_outputs: tuple[str, ...] = ()
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    timeout_seconds: float = 300.0
    resumable: bool = True
    status: WorkflowStatus = WorkflowStatus.READY

    def validate(self) -> "WorkflowDefinition":
        if not self.workflow_id.strip() or not self.name.strip() or not self.agent_id.strip():
            raise ValueError("workflow id, name and agent are required")
        if self.timeout_seconds <= 0:
            raise ValueError("workflow timeout must be positive")
        self.retry_policy.validate()
        ids = {step.step_id for step in self.steps}
        if len(ids) != len(self.steps):
            raise ValueError("workflow step ids must be unique")
        for step in self.steps:
            step.validate()
            if any(parent not in ids for parent in step.depends_on):
                raise ValueError(f"unknown dependency in step {step.step_id}")
        return self

    def as_dict(self) -> dict[str, object]:
        return {
            "workflow_id": self.workflow_id,
            "name": self.name,
            "description": self.description,
            "version": self.version,
            "agent_id": self.agent_id,
            "input_schema": self.input_schema,
            "steps": [step.as_dict() for step in self.steps],
            "tool_requirements": list(self.tool_requirements),
            "human_gates": [gate.value for gate in self.human_gates],
            "verifier": self.verifier,
            "artifact_outputs": list(self.artifact_outputs),
            "retry_policy": self.retry_policy.as_dict(),
            "timeout_seconds": self.timeout_seconds,
            "resumable": self.resumable,
            "status": self.status.value,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "WorkflowDefinition":
        steps_raw = raw.get("steps", [])
        retry = raw.get("retry_policy", {})
        retry_values = retry if isinstance(retry, dict) else {}
        gates = raw.get("human_gates", [])
        return cls(
            workflow_id=str(raw.get("workflow_id", "")),
            name=str(raw.get("name", "")),
            description=str(raw.get("description", "")),
            version=str(raw.get("version", "1.0.0")),
            agent_id=str(raw.get("agent_id", "")),
            input_schema=_as_dict(raw.get("input_schema", {})),
            steps=tuple(WorkflowStep.from_dict(item) for item in _as_items(steps_raw) if isinstance(item, dict)),
            tool_requirements=tuple(str(item) for item in _as_items(raw.get("tool_requirements", ())) if isinstance(item, (str, int))),
            human_gates=tuple(HumanGate(str(item)) for item in _as_items(gates)),
            verifier=str(raw.get("verifier", "outputs_exist")),
            artifact_outputs=tuple(str(item) for item in _as_items(raw.get("artifact_outputs", ())) if isinstance(item, (str, int))),
            retry_policy=RetryPolicy(_as_int(retry_values.get("max_attempts", 1), 1), _as_float(retry_values.get("backoff_seconds", 0.0), 0.0)),
            timeout_seconds=_as_float(raw.get("timeout_seconds", 300.0), 300.0),
            resumable=bool(raw.get("resumable", True)),
            status=WorkflowStatus(str(raw.get("status", WorkflowStatus.READY.value))),
        )


@dataclass(frozen=True)
class StepResult:
    output: dict[str, Any] = field(default_factory=dict)
    artifacts: tuple[str, ...] = ()
    verified: bool = True
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass
class WorkflowRun:
    run_id: str
    workflow_id: str
    agent_id: str
    inputs: dict[str, Any]
    status: WorkflowStatus = WorkflowStatus.PENDING
    created_at: str = ""
    started_at: str = ""
    completed_at: str = ""
    current_step_id: str = ""
    steps: list[WorkflowStep] = field(default_factory=list)
    outputs: dict[str, Any] = field(default_factory=dict)
    artifacts: list[str] = field(default_factory=list)
    decisions: list[dict[str, object]] = field(default_factory=list)
    error: str = ""
    retry_count: int = 0
    provider: str = ""
    model: str = ""
    warning: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "workflow_id": self.workflow_id,
            "agent_id": self.agent_id,
            "inputs": self.inputs,
            "status": self.status.value,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "current_step_id": self.current_step_id,
            "steps": [step.as_dict() for step in self.steps],
            "outputs": self.outputs,
            "artifacts": self.artifacts,
            "decisions": self.decisions,
            "error": self.error,
            "retry_count": self.retry_count,
            "provider": self.provider,
            "model": self.model,
            "warning": self.warning,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, object]) -> "WorkflowRun":
        steps_raw = raw.get("steps", [])
        return cls(
            run_id=str(raw.get("run_id", "")),
            workflow_id=str(raw.get("workflow_id", "")),
            agent_id=str(raw.get("agent_id", "")),
            inputs=_as_dict(raw.get("inputs", {})),
            status=WorkflowStatus(str(raw.get("status", WorkflowStatus.PENDING.value))),
            created_at=str(raw.get("created_at", "")),
            started_at=str(raw.get("started_at", "")),
            completed_at=str(raw.get("completed_at", "")),
            current_step_id=str(raw.get("current_step_id", "")),
            steps=[WorkflowStep.from_dict(item) for item in _as_items(steps_raw) if isinstance(item, dict)],
            outputs=_as_dict(raw.get("outputs", {})),
            artifacts=[str(item) for item in _as_items(raw.get("artifacts", []))],
            decisions=[_as_dict(item) for item in _as_items(raw.get("decisions", [])) if isinstance(item, dict)],
            error=str(raw.get("error", "")),
            retry_count=_as_int(raw.get("retry_count", 0), 0),
            provider=str(raw.get("provider", "")),
            model=str(raw.get("model", "")),
            warning=str(raw.get("warning", "")),
        )


__all__ = [
    "HumanGate",
    "RetryPolicy",
    "StepResult",
    "StepStatus",
    "WorkflowDefinition",
    "WorkflowRun",
    "WorkflowStatus",
    "WorkflowStep",
]
