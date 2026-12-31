"""Autonomous task composition above the certified workflow engine."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable
from uuid import uuid4

from lco.agents.registry import AgentRegistry
from lco.providers import ModelRouter, ProductTaskType
from lco.runtime.run_store import ProductRunStatus, RunStore
from lco.workflows import (
    HumanGate,
    RetryPolicy,
    TaskIntakeRequest,
    UserTaskIntake,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowRun,
    WorkflowStatus,
    WorkflowStep,
)

from .desktop import DesktopApplicationResolver, DesktopLaunch, DesktopResolverError
from .models import AutonomousEvidence, AutonomousTask, AutonomousTaskStatus, StrategySwitch


@dataclass(frozen=True)
class AutonomousPlan:
    task_id: str
    workflow_id: str
    agent_id: str
    provider: str
    model: str
    intent: str
    task_type: str
    tools: tuple[str, ...]
    step_names: tuple[str, ...]
    summary: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "workflow_id": self.workflow_id,
            "agent_id": self.agent_id,
            "provider": self.provider,
            "model": self.model,
            "intent": self.intent,
            "task_type": self.task_type,
            "tools": list(self.tools),
            "step_names": list(self.step_names),
            "summary": self.summary,
            "reason": self.reason,
        }


StrategyHandler = Callable[[], Any]


class AutonomousTaskEngine:
    """Durable task coordinator that delegates execution to WorkflowEngine.

    The class intentionally does not execute arbitrary model text or shell
    commands.  It composes an existing governed workflow, persists selection
    and evidence, and lets the certified engine/Verifier perform the work.
    """

    def __init__(
        self,
        workspace: str | Path,
        *,
        state_dir: str | Path,
        workflow_engine: WorkflowEngine,
        task_intake: UserTaskIntake,
        model_router: ModelRouter | None = None,
        agent_registry: AgentRegistry | None = None,
        run_store: RunStore | None = None,
        desktop_resolver: DesktopApplicationResolver | None = None,
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.state_dir = Path(state_dir).resolve()
        self.task_dir = self.state_dir / "autonomous_tasks"
        self.checkpoint_dir = self.state_dir / "autonomous_checkpoints"
        self.task_dir.mkdir(parents=True, exist_ok=True)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.workflow_engine = workflow_engine
        self.task_intake = task_intake
        self.model_router = model_router
        self.agent_registry = agent_registry
        self.run_store = run_store
        self.desktop = desktop_resolver or DesktopApplicationResolver()

    def create(
        self,
        objective: str,
        *,
        inputs: dict[str, Any] | None = None,
        agent_id: str = "AUTO",
        model: str = "AUTO",
        authorization_mode: str = "SAFE_AUTO",
        max_retries: int = 2,
        timeout_seconds: float = 900.0,
    ) -> AutonomousTask:
        objective = objective.strip()
        if not objective:
            raise ValueError("objective is required")
        task = AutonomousTask(
            task_id=f"auto-{uuid4().hex}",
            objective=objective,
            normalized_objective=" ".join(objective.split()),
            selected_agent="" if agent_id == "AUTO" else agent_id,
            model=model,
            inputs=dict(inputs or {}),
            authorization_mode=authorization_mode,
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
        )
        self._save(task.validate())
        return task

    def get(self, task_id: str) -> AutonomousTask:
        path = self.task_dir / f"{task_id}.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KeyError(task_id) from exc
        if not isinstance(raw, dict):
            raise ValueError(f"invalid autonomous task: {task_id}")
        return AutonomousTask.from_dict(raw)

    def list(self) -> tuple[AutonomousTask, ...]:
        tasks: list[AutonomousTask] = []
        for path in sorted(self.task_dir.glob("auto-*.json")):
            try:
                tasks.append(self.get(path.stem))
            except (KeyError, ValueError, OSError, json.JSONDecodeError):
                continue
        return tuple(sorted(tasks, key=lambda item: (item.created_at, item.task_id), reverse=True))

    def analyze(self, task_id: str) -> AutonomousPlan:
        task = self.get(task_id)
        self._set(task, AutonomousTaskStatus.ANALYZING)
        intent, task_type = self._classify(task.objective)
        # Explicit typed file inputs are an autonomous operation contract; do
        # not let the generic office template intercept them before the safe
        # dynamic filesystem workflow is composed.
        if task.inputs.get("content") is not None or (task.inputs.get("path") and intent in {"inspect_file", "read_file"}):
            intake_plan = self._dynamic_plan(task, intent, task_type, "typed autonomous inputs")
        else:
            try:
                request = TaskIntakeRequest(
                    task.objective,
                    workspace=self.workspace,
                    agent_id=task.selected_agent or "AUTO",
                    model=task.model or "AUTO",
                    authorization_level=task.authorization_mode,
                )
                intake_plan = self.task_intake.plan(request)
            except (KeyError, RuntimeError, ValueError) as exc:
                # A deterministic fallback is safe and explicit: it never grants
                # new capabilities; it creates only a confined, typed workflow.
                intake_plan = self._dynamic_plan(task, intent, task_type, str(exc))
        workflow_id = intake_plan.workflow_id
        provider_id = intake_plan.provider_id
        selected_model = intake_plan.model
        if (provider_id in {"", "AUTO"} or selected_model in {"", "AUTO"}) and self.model_router is not None:
            # Selection is recorded even when health is UNKNOWN; execution and
            # completion still require the actual provider/tool evidence.
            candidates = self.model_router.catalog.list()
            preferred = next((item for item in candidates if item.provider_id == "qwen-code" and item.default_model), None)
            preferred = preferred or next((item for item in candidates if item.default_model), None)
            if preferred is not None:
                provider_id = preferred.provider_id
                selected_model = selected_model if selected_model not in {"", "AUTO"} else preferred.default_model
        task.generated_workflow_id = workflow_id
        task.selected_agent = intake_plan.agent_id
        task.provider = provider_id
        task.model = selected_model
        task.intent = intent
        task.task_type = task_type
        task.selected_tools = intake_plan.tools
        task.human_gates = intake_plan.human_gates
        defaults = {
            "browser-readonly": {"report_path": "browser-report.md"},
            "office-browser-readonly": {"report_path": "browser-report.md"},
            "compare-datasets": {"report_path": "comparison.json"},
        }.get(workflow_id, {})
        for key, value in defaults.items():
            task.inputs.setdefault(key, value)
        task.steps = [
            {"step_id": step.step_id, "name": step.name, "type": step.type, "depends_on": list(step.depends_on), "gate": step.gate.value}
            for step in self.workflow_engine.get_definition(workflow_id).steps
        ]
        task.evidence.append(AutonomousEvidence("routing", json.dumps({"intent": intent, "task_type": task_type, "agent": task.selected_agent, "provider": task.provider, "model": task.model, "tools": list(task.selected_tools)}, ensure_ascii=False, sort_keys=True), True))
        self._set(task, AutonomousTaskStatus.READY)
        self._checkpoint(task)
        return AutonomousPlan(task.task_id, workflow_id, task.selected_agent, task.provider, task.model, intent, task_type, task.selected_tools, tuple(item["name"] for item in task.steps), intake_plan.summary, f"task_type={task_type}; tools={bool(task.selected_tools)}")

    def execute(self, task_id: str, *, approval: bool = False) -> AutonomousTask:
        task = self.get(task_id)
        if not task.generated_workflow_id:
            self.analyze(task_id)
            task = self.get(task_id)
        if task.authorization_mode in {"REAL_ACTION", "WAITING_USER"} and not approval:
            self._set(task, AutonomousTaskStatus.WAITING_USER)
            return task
        self._set(task, AutonomousTaskStatus.RUNNING)
        task.started_at = task.started_at or datetime.now(UTC).isoformat()
        self._save(task)
        try:
            workflow_run = self.workflow_engine.create_run(task.generated_workflow_id, task.inputs, provider=task.provider, model=task.model)
            task.run_id = workflow_run.run_id
            if self.run_store is not None:
                for record in self.run_store.list():
                    if record.metadata.get("workflow_run_id") == workflow_run.run_id:
                        metadata = dict(record.metadata)
                        metadata["autonomous_task_id"] = task.task_id
                        self.run_store.update(record.run_id, metadata=metadata)
                        break
            self._checkpoint(task)
            result = self.workflow_engine.execute(workflow_run.run_id, approval=approval)
            return self._consume_workflow_result(task, result)
        except Exception as exc:  # execution boundary; never report false completion
            task.errors.append(f"{type(exc).__name__}: {exc}")
            self._set(task, AutonomousTaskStatus.FAILED)
            return task

    def resume(self, task_id: str, *, approval: bool = False) -> AutonomousTask:
        task = self.get(task_id)
        if not task.run_id:
            return self.execute(task_id, approval=approval)
        try:
            result = self.workflow_engine.resume(task.run_id, approval=approval)
            return self._consume_workflow_result(task, result)
        except (KeyError, ValueError) as exc:
            task.errors.append(f"resume: {exc}")
            self._set(task, AutonomousTaskStatus.INTERRUPTED)
            task.recovery_state = "RECOVERABLE"
            return task

    def stop(self, task_id: str, reason: str = "stop richiesto") -> AutonomousTask:
        task = self.get(task_id)
        if task.run_id:
            try:
                self.workflow_engine.stop(task.run_id, reason)
            except KeyError:
                pass
        task.errors.append(reason)
        self._set(task, AutonomousTaskStatus.PAUSED)
        task.recovery_state = "RESUMABLE"
        self._checkpoint(task)
        return task

    def recover(self) -> tuple[AutonomousTask, ...]:
        recovered: list[AutonomousTask] = []
        for task in self.list():
            if task.status not in {AutonomousTaskStatus.RUNNING, AutonomousTaskStatus.VERIFYING, AutonomousTaskStatus.WAITING_TOOL}:
                continue
            if task.run_id:
                try:
                    run = self.workflow_engine.get_run(task.run_id)
                    if run.status in {WorkflowStatus.RUNNING, WorkflowStatus.WAITING_USER, WorkflowStatus.VERIFYING}:
                        continue
                except KeyError:
                    pass
            task.recovery_state = "RECOVERABLE"
            task.errors.append("task interrotto dopo il riavvio")
            self._set(task, AutonomousTaskStatus.INTERRUPTED)
            recovered.append(task)
        return tuple(recovered)

    def run_with_strategy(
        self,
        task_id: str,
        strategies: Iterable[tuple[str, StrategyHandler]],
        *,
        provider: str = "",
        model: str = "",
        tool: str = "",
    ) -> AutonomousTask:
        """Run a real callable strategy with bounded, auditable fallback."""

        task = self.get(task_id)
        candidates = tuple(strategies)
        if not candidates:
            raise ValueError("at least one strategy is required")
        self._set(task, AutonomousTaskStatus.RUNNING)
        last_error = ""
        for index, (name, handler) in enumerate(candidates):
            try:
                value = handler()
                task.result = {"strategy": name, "value": value}
                task.evidence.append(AutonomousEvidence("strategy_result", name, True, {"provider": provider, "model": model, "tool": tool}))
                self._set(task, AutonomousTaskStatus.COMPLETED)
                task.progress = 1.0
                self._save(task)
                return task
            except Exception as exc:  # strategy boundary
                last_error = f"{type(exc).__name__}: {exc}"
                task.errors.append(f"{name}: {last_error}")
                if index + 1 < len(candidates):
                    selected = candidates[index + 1][0]
                    task.strategy_switches.append(StrategySwitch(last_error, name, selected, provider, model, tool, "RETRY"))
                    self._set(task, AutonomousTaskStatus.SWITCHING_STRATEGY)
                    self._checkpoint(task)
        task.errors.append(last_error or "strategy non riuscita")
        self._set(task, AutonomousTaskStatus.FAILED)
        return task

    def launch_desktop(self, task_id: str, application: str, *, timeout_seconds: float = 10.0) -> DesktopLaunch:
        task = self.get(task_id)
        if task.authorization_mode in {"REAL_ACTION", "WAITING_USER"}:
            raise DesktopResolverError("azione desktop protetta: serve Human Gate")
        task.selected_tools = tuple(sorted(set((*task.selected_tools, "desktop_resolver"))))
        self._set(task, AutonomousTaskStatus.RUNNING)
        launch = self.desktop.launch(application, timeout_seconds=timeout_seconds)
        task.result = {"desktop": launch.as_dict()}
        task.evidence.append(AutonomousEvidence("desktop_window", launch.window_title, launch.verified, {"pid": launch.pid, "window_handle": launch.window_handle}))
        self._save(task)
        return launch

    def close_desktop(self, task_id: str, launch: DesktopLaunch) -> AutonomousTask:
        task = self.get(task_id)
        self.desktop.stop(launch)
        task.result["desktop_closed"] = True
        task.progress = 1.0
        self._set(task, AutonomousTaskStatus.COMPLETED)
        return task

    def _consume_workflow_result(self, task: AutonomousTask, result: WorkflowRun) -> AutonomousTask:
        task.run_id = result.run_id
        task.result = result.outputs
        task.artifacts = list(result.artifacts)
        task.retry_count = result.retry_count
        task.errors.extend([result.error] if result.error else [])
        task.progress = 1.0 if result.status is WorkflowStatus.COMPLETED else 0.0
        task.evidence.append(AutonomousEvidence("workflow_run", result.run_id, result.status is WorkflowStatus.COMPLETED, {"status": result.status.value, "artifacts": list(result.artifacts)}))
        mapping = {
            WorkflowStatus.COMPLETED: AutonomousTaskStatus.COMPLETED,
            WorkflowStatus.WAITING_USER: AutonomousTaskStatus.WAITING_USER,
            WorkflowStatus.STOPPED: AutonomousTaskStatus.PAUSED,
            WorkflowStatus.ROLLED_BACK: AutonomousTaskStatus.ROLLED_BACK,
            WorkflowStatus.FAILED: AutonomousTaskStatus.FAILED,
            WorkflowStatus.VERIFYING: AutonomousTaskStatus.VERIFYING,
        }
        self._set(task, mapping.get(result.status, AutonomousTaskStatus.FAILED))
        if task.status is AutonomousTaskStatus.COMPLETED:
            task.completed_at = datetime.now(UTC).isoformat()
        self._checkpoint(task)
        return task

    def _dynamic_plan(self, task: AutonomousTask, intent: str, task_type: str, error: str):
        path = str(task.inputs.get("path", "autonomous-result.txt"))
        tools: tuple[str, ...]
        if task.inputs.get("content") is not None:
            step_type = "write_text"
            name = "Scrittura confinata"
            input_data = {"path": path, "content": str(task.inputs.get("content", ""))}
            tools = ("filesystem",)
        elif intent in {"inspect_file", "read_file"}:
            step_type = "read_text"
            name = "Lettura confinata"
            input_data = {"path": path}
            tools = ("filesystem",)
        else:
            step_type = "noop"
            name = "Analisi senza effetti"
            input_data = {"objective": task.objective}
            tools = ()
        workflow_id = f"autonomous-{task.task_id}"
        definition = WorkflowDefinition(
            workflow_id,
            "Autonomous task",
            task.objective,
            "1.0.0",
            task.selected_agent or "lco",
            steps=(WorkflowStep("step-1", name, step_type, input=input_data, tool=step_type, retry_policy=RetryPolicy(task.max_retries + 1)),),
            tool_requirements=tools,
            human_gates=(HumanGate.SAFE_AUTO,),
            artifact_outputs=("txt",) if step_type == "write_text" else (),
            timeout_seconds=task.timeout_seconds,
        )
        self.workflow_engine.register(definition)
        task.evidence.append(AutonomousEvidence("dynamic_composition_fallback", error, True, {"workflow_id": workflow_id}))
        from lco.workflows import TaskIntakePlan

        return TaskIntakePlan(workflow_id, task.selected_agent or "lco", task.provider or "", task.model or "", task.objective, tools, definition.artifact_outputs, tuple(gate.value for gate in definition.human_gates), (name,), task.inputs)

    @staticmethod
    def _classify(objective: str) -> tuple[str, str]:
        text = objective.casefold()
        if any(term in text for term in ("apri", "avvia", "notepad", "calcolatrice", "desktop")):
            return "desktop_open", ProductTaskType.GENERAL.value
        if any(term in text for term in ("codice", "bug", "funzione", "test", "progetto")):
            return "coding", ProductTaskType.CODING.value
        if any(term in text for term in ("browser", "pagina", "web", "internet")):
            return "browser_readonly", ProductTaskType.BROWSER.value
        if any(term in text for term in ("leggi", "leggere", "controlla", "ispeziona")):
            return "inspect_file", ProductTaskType.DOCUMENT.value
        if any(term in text for term in ("excel", "csv", "documento", "report", "dati")):
            return "office", ProductTaskType.DOCUMENT.value
        return "general", ProductTaskType.GENERAL.value

    def _set(self, task: AutonomousTask, status: AutonomousTaskStatus) -> None:
        task.status = status
        task.updated_at = datetime.now(UTC).isoformat()
        self._save(task)
        if self.run_store is not None and task.run_id:
            product_status = {
                AutonomousTaskStatus.RUNNING: ProductRunStatus.RUNNING,
                AutonomousTaskStatus.WAITING_TOOL: ProductRunStatus.WAITING_TOOL,
                AutonomousTaskStatus.WAITING_USER: ProductRunStatus.WAITING_TOOL,
                AutonomousTaskStatus.VERIFYING: ProductRunStatus.VERIFYING,
                AutonomousTaskStatus.COMPLETED: ProductRunStatus.COMPLETED,
                AutonomousTaskStatus.PAUSED: ProductRunStatus.STOPPED,
                AutonomousTaskStatus.INTERRUPTED: ProductRunStatus.INTERRUPTED,
                AutonomousTaskStatus.FAILED: ProductRunStatus.ERROR,
                AutonomousTaskStatus.SAFE_ABORT: ProductRunStatus.ERROR,
                AutonomousTaskStatus.ROLLED_BACK: ProductRunStatus.ROLLED_BACK,
            }.get(status)
            if product_status is not None:
                for record in self.run_store.list():
                    if record.metadata.get("autonomous_task_id") == task.task_id:
                        self.run_store.update(record.run_id, status=product_status, phase=status.value, progress=task.progress, error=task.errors[-1] if task.errors else "")
                        break

    def _checkpoint(self, task: AutonomousTask) -> None:
        path = self.checkpoint_dir / f"{task.task_id}.json"
        task.checkpoint = str(path)
        self._save(task)
        fd, temp_name = tempfile.mkstemp(prefix=f"{task.task_id}-", suffix=".tmp", dir=self.checkpoint_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(task.canonical_json())
                handle.write("\n")
            Path(temp_name).replace(path)
        finally:
            if os.path.exists(temp_name):
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass

    def _save(self, task: AutonomousTask) -> None:
        task.validate()
        path = self.task_dir / f"{task.task_id}.json"
        fd, temp_name = tempfile.mkstemp(prefix=f"{task.task_id}-", suffix=".tmp", dir=self.task_dir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(task.as_dict(), handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
            Path(temp_name).replace(path)
        finally:
            if os.path.exists(temp_name):
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass


__all__ = ["AutonomousPlan", "AutonomousTaskEngine", "StrategyHandler"]
