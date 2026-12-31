"""Persistent deterministic automations, deliberately separate from assistants."""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Callable


class AutomationRunState(StrEnum):
    READY = "READY"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class AutomationStep:
    step_id: str
    operation: str
    parameters: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AutomationDefinition:
    automation_id: str
    name: str
    trigger: str
    schedule: str
    conditions: tuple[str, ...]
    deterministic_steps: tuple[AutomationStep, ...]
    retries: int
    timeout_seconds: float
    output: str
    failure_policy: str
    enabled: bool = True


@dataclass(frozen=True)
class AutomationRun:
    run_id: str
    automation_id: str
    state: AutomationRunState
    started_at: str
    finished_at: str
    completed_steps: tuple[str, ...]
    error: str = ""


class AutomationStore:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def save(self, definition: AutomationDefinition) -> None:
        with self._lock:
            definitions = {item.automation_id: item for item in self.list()}
            definitions[definition.automation_id] = definition
            payload = {
                "schema": "lco.automations.v1",
                "automations": [self._encode(item) for item in definitions.values()],
            }
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(self.path)

    def list(self) -> tuple[AutomationDefinition, ...]:
        if not self.path.is_file():
            return ()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ()
        return tuple(self._decode(raw) for raw in payload.get("automations", []) if isinstance(raw, dict))

    @staticmethod
    def _encode(item: AutomationDefinition) -> dict[str, object]:
        return asdict(item)

    @staticmethod
    def _decode(raw: dict[str, object]) -> AutomationDefinition:
        steps_raw = raw.get("deterministic_steps", [])
        steps = tuple(
            AutomationStep(
                str(item.get("step_id", "")),
                str(item.get("operation", "")),
                dict(item.get("parameters", {})) if isinstance(item.get("parameters"), dict) else {},
            )
            for item in steps_raw
            if isinstance(item, dict)
        ) if isinstance(steps_raw, list) else ()
        conditions_raw = raw.get("conditions", [])
        retries_raw = raw.get("retries", 0)
        timeout_raw = raw.get("timeout_seconds", 30.0)
        return AutomationDefinition(
            automation_id=str(raw.get("automation_id", "")),
            name=str(raw.get("name", "")),
            trigger=str(raw.get("trigger", "manual")),
            schedule=str(raw.get("schedule", "")),
            conditions=tuple(str(item) for item in conditions_raw) if isinstance(conditions_raw, list) else (),
            deterministic_steps=steps,
            retries=retries_raw if isinstance(retries_raw, int) and not isinstance(retries_raw, bool) else 0,
            timeout_seconds=float(timeout_raw) if isinstance(timeout_raw, (int, float)) and not isinstance(timeout_raw, bool) else 30.0,
            output=str(raw.get("output", "")),
            failure_policy=str(raw.get("failure_policy", "stop")),
            enabled=bool(raw.get("enabled", True)),
        )


class DeterministicAutomationExecutor:
    """Executes the stored steps unchanged; conversation state is never consulted."""

    def execute(
        self,
        definition: AutomationDefinition,
        operations: dict[str, Callable[[dict[str, object]], object]],
        *,
        run_id: str,
    ) -> AutomationRun:
        started = datetime.now(UTC).isoformat()
        completed: list[str] = []
        if not definition.enabled:
            return AutomationRun(run_id, definition.automation_id, AutomationRunState.CANCELLED, started, started, (), "Automazione disabilitata")
        for step in definition.deterministic_steps:
            operation = operations.get(step.operation)
            if operation is None:
                return AutomationRun(run_id, definition.automation_id, AutomationRunState.FAILED, started, datetime.now(UTC).isoformat(), tuple(completed), f"Operazione non disponibile: {step.operation}")
            try:
                operation(dict(step.parameters))
            except Exception as exc:  # boundary: adapters have heterogeneous failures
                return AutomationRun(run_id, definition.automation_id, AutomationRunState.FAILED, started, datetime.now(UTC).isoformat(), tuple(completed), str(exc))
            completed.append(step.step_id)
        return AutomationRun(run_id, definition.automation_id, AutomationRunState.COMPLETED, started, datetime.now(UTC).isoformat(), tuple(completed))


__all__ = [
    "AutomationDefinition",
    "AutomationRun",
    "AutomationRunState",
    "AutomationStep",
    "AutomationStore",
    "DeterministicAutomationExecutor",
]
