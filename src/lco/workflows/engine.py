"""Persistent, stoppable workflow execution above the certified LCO core."""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from lco.runtime.run_store import ProductRunStatus, RunStore
from lco.runtime.tool_governance import ToolGovernance

from .artifacts import ArtifactManager, ArtifactRecord
from .gates import GateDecision, HumanGatePolicy
from .models import StepResult, StepStatus, WorkflowDefinition, WorkflowRun, WorkflowStatus, WorkflowStep

StepHandler = Callable[[WorkflowStep, WorkflowRun, dict[str, Any]], StepResult]
Verifier = Callable[[WorkflowRun], bool]


@dataclass(frozen=True)
class WorkflowPreview:
    workflow_id: str
    workflow_name: str
    agent_id: str
    tools: tuple[str, ...]
    artifacts: tuple[str, ...]
    human_gates: tuple[str, ...]
    step_names: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {
            "workflow_id": self.workflow_id,
            "workflow_name": self.workflow_name,
            "agent_id": self.agent_id,
            "tools": list(self.tools),
            "artifacts": list(self.artifacts),
            "human_gates": list(self.human_gates),
            "step_names": list(self.step_names),
        }


class WorkflowEngine:
    def __init__(self, workspace: str | Path, *, state_dir: str | Path | None = None, run_store: RunStore | None = None, artifact_manager: ArtifactManager | None = None) -> None:
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.state_dir = (Path(state_dir) if state_dir is not None else self.workspace / ".lco-state" / "workflows").resolve()
        self.run_dir = self.state_dir / "runs"
        self.definition_dir = self.state_dir / "definitions"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.definition_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts = artifact_manager or ArtifactManager(self.state_dir / "artifacts", allowed_roots=(self.workspace,))
        self.run_store = run_store
        self._definitions: dict[str, WorkflowDefinition] = {}
        self._handlers: dict[str, StepHandler] = {}
        self._verifiers: dict[str, Verifier] = {}
        self._stops: dict[str, threading.Event] = {}
        self._lock = threading.RLock()
        self._gate = HumanGatePolicy()
        self._register_builtins()

    def _register_builtins(self) -> None:
        self.register_handler("noop", lambda _step, _run, _inputs: StepResult(output=dict(_inputs)))
        self.register_handler("read_text", self._read_text)
        self.register_handler("write_text", self._write_text)
        self.register_handler("compare_text", self._compare_text)
        self.register_handler("generate_markdown", self._generate_markdown)
        self.register_handler("generate_json", self._generate_json)
        self.register_handler("powershell", self._powershell)
        self.register_handler("browser_readonly", self._browser_readonly)
        self.register_handler("sleep", self._sleep)
        self.register_verifier("outputs_exist", lambda run: all(step.status in {StepStatus.COMPLETED, StepStatus.SKIPPED} for step in run.steps))

    def register_handler(self, step_type: str, handler: StepHandler) -> None:
        if not step_type.strip():
            raise ValueError("step_type is required")
        self._handlers[step_type] = handler

    def handler_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def register_verifier(self, name: str, verifier: Verifier) -> None:
        self._verifiers[name] = verifier

    def register(self, definition: WorkflowDefinition) -> WorkflowDefinition:
        definition.validate()
        with self._lock:
            self._definitions[definition.workflow_id] = definition
            self._atomic_write(self.definition_dir / f"{definition.workflow_id}.json", definition.as_dict())
        return definition

    def definitions(self) -> tuple[WorkflowDefinition, ...]:
        with self._lock:
            for path in self.definition_dir.glob("*.json"):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        definition = WorkflowDefinition.from_dict(raw).validate()
                        self._definitions.setdefault(definition.workflow_id, definition)
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    continue
            return tuple(self._definitions[key] for key in sorted(self._definitions))

    def get_definition(self, workflow_id: str) -> WorkflowDefinition:
        if workflow_id not in self._definitions:
            self.definitions()
        try:
            return self._definitions[workflow_id]
        except KeyError as exc:
            raise KeyError(f"workflow not found: {workflow_id}") from exc

    def preview(self, workflow_id: str) -> WorkflowPreview:
        definition = self.get_definition(workflow_id)
        gates = tuple(gate.value for gate in definition.human_gates)
        gates += tuple(step.gate.value for step in definition.steps if step.gate not in definition.human_gates)
        return WorkflowPreview(workflow_id, definition.name, definition.agent_id, definition.tool_requirements, definition.artifact_outputs, gates, tuple(step.name for step in definition.steps))

    def create_run(self, workflow_id: str, inputs: dict[str, Any], *, provider: str = "", model: str = "", run_id: str | None = None) -> WorkflowRun:
        definition = self.get_definition(workflow_id)
        now = datetime.now(UTC).isoformat()
        run = WorkflowRun(run_id or f"workflow-{uuid4().hex}", definition.workflow_id, definition.agent_id, dict(inputs), WorkflowStatus.PENDING, now, provider=provider, model=model, steps=[WorkflowStep.from_dict(step.as_dict()) for step in definition.steps])
        self._save_run(run)
        if self.run_store is not None:
            record = self.run_store.create(f"workflow:{definition.name}", agent_id=definition.agent_id, provider=provider, model=model)
            self.run_store.update(record.run_id, status=ProductRunStatus.PREPARING, phase="workflow", metadata={"workflow_run_id": run.run_id})
        return run

    def get_run(self, run_id: str) -> WorkflowRun:
        path = self.run_dir / f"{run_id}.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KeyError(run_id) from exc
        if not isinstance(raw, dict):
            raise ValueError(f"invalid workflow run: {run_id}")
        return WorkflowRun.from_dict(raw)

    def history(self, *, workflow_id: str | None = None) -> tuple[WorkflowRun, ...]:
        runs: list[WorkflowRun] = []
        for path in sorted(self.run_dir.glob("*.json")):
            try:
                run = WorkflowRun.from_dict(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
            if workflow_id is None or run.workflow_id == workflow_id:
                runs.append(run)
        return tuple(runs)

    def run(self, workflow_id: str, inputs: dict[str, Any], *, approval: bool = False, provider: str = "", model: str = "") -> WorkflowRun:
        run = self.create_run(workflow_id, inputs, provider=provider, model=model)
        return self.execute(run.run_id, approval=approval)

    def execute(self, run_id: str, *, approval: bool = False) -> WorkflowRun:
        run = self.get_run(run_id)
        definition = self.get_definition(run.workflow_id)
        stop_event = self._stops.setdefault(run_id, threading.Event())
        stop_event.clear()
        if run.status in {WorkflowStatus.COMPLETED, WorkflowStatus.ROLLED_BACK}:
            return run
        if run.status in {WorkflowStatus.PENDING, WorkflowStatus.READY, WorkflowStatus.STOPPED, WorkflowStatus.WAITING_USER, WorkflowStatus.FAILED}:
            run.status = WorkflowStatus.RUNNING
            if not run.started_at:
                run.started_at = datetime.now(UTC).isoformat()
            self._save_run(run)
        started = time.monotonic()
        try:
            for step in run.steps:
                run.current_step_id = step.step_id
                if stop_event.is_set():
                    return self._stop_run(run)
                if time.monotonic() - started > definition.timeout_seconds:
                    run.error = "workflow timeout"
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                if step.status is StepStatus.COMPLETED:
                    continue
                if any(self._step_by_id(run, parent).status not in {StepStatus.COMPLETED, StepStatus.SKIPPED} for parent in step.depends_on):
                    step.status = StepStatus.FAILED
                    step.error = "dipendenza non completata"
                    run.error = step.error
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                if step.condition and not self._condition(step.condition, run):
                    step.status = StepStatus.SKIPPED
                    step.completed_at = datetime.now(UTC).isoformat()
                    self._save_run(run)
                    continue
                gate_result = self._gate.evaluate(step.gate, approved=approval)
                run.decisions.append({"step_id": step.step_id, "gate": step.gate.value, "decision": gate_result.decision.value, "message": gate_result.message, "at": datetime.now(UTC).isoformat()})
                if gate_result.decision is GateDecision.WAITING_USER:
                    step.status = StepStatus.WAITING_USER
                    run.status = WorkflowStatus.WAITING_USER
                    self._save_and_return(run)
                    return run
                if gate_result.decision in {GateDecision.BLOCKED, GateDecision.REJECTED}:
                    step.status = StepStatus.FAILED
                    step.error = gate_result.message
                    run.error = gate_result.message
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                handler = self._handlers.get(step.type)
                if handler is None:
                    step.status = StepStatus.FAILED
                    step.error = f"strumento non disponibile: {step.type}"
                    run.error = step.error
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                step.status = StepStatus.RUNNING
                step.started_at = datetime.now(UTC).isoformat()
                self._save_run(run)
                result: StepResult | None = None
                while step.retry_count < step.retry_policy.max_attempts:
                    try:
                        result = self._execute_step(handler, step, run)
                        break
                    except Exception as exc:  # tool boundary; result is persisted below
                        step.retry_count += 1
                        run.retry_count += 1
                        step.error = f"{type(exc).__name__}: {exc}"
                        if step.retry_count < step.retry_policy.max_attempts:
                            if step.retry_policy.backoff_seconds:
                                time.sleep(step.retry_policy.backoff_seconds)
                            step.status = StepStatus.READY
                            self._save_run(run)
                if stop_event.is_set():
                    return self._stop_run(run)
                if result is None:
                    step.status = StepStatus.FAILED
                    run.error = step.error or "step non riuscito"
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                if not result.verified:
                    step.status = StepStatus.FAILED
                    step.error = "verifica dello step non superata"
                    run.error = step.error
                    run.status = WorkflowStatus.FAILED
                    return self._save_and_return(run)
                step.output = dict(result.output)
                step.status = StepStatus.COMPLETED
                step.completed_at = datetime.now(UTC).isoformat()
                run.outputs[step.step_id] = dict(result.output)
                for artifact_path in result.artifacts:
                    record = self.artifacts.register(artifact_path, run_id=run.run_id, workflow_id=run.workflow_id, source_step=step.step_id, metadata=result.metadata)
                    run.artifacts.append(record.artifact_id)
                self._save_run(run)
            run.status = WorkflowStatus.VERIFYING
            self._save_run(run)
            verifier = self._verifiers.get(definition.verifier)
            if verifier is not None and not verifier(run):
                run.status = WorkflowStatus.FAILED
                run.error = "verifica finale non superata"
                return self._save_and_return(run)
            run.status = WorkflowStatus.COMPLETED
            run.completed_at = datetime.now(UTC).isoformat()
            return self._save_and_return(run)
        finally:
            self._stops.pop(run_id, None)

    def stop(self, run_id: str, reason: str = "stop richiesto dall'utente") -> WorkflowRun:
        event = self._stops.setdefault(run_id, threading.Event())
        event.set()
        run = self.get_run(run_id)
        run.error = reason
        run.status = WorkflowStatus.STOPPED
        for step in run.steps:
            if step.status is StepStatus.RUNNING:
                step.status = StepStatus.STOPPED
        return self._save_and_return(run)

    def resume(self, run_id: str, *, approval: bool = False) -> WorkflowRun:
        run = self.get_run(run_id)
        if run.status not in {WorkflowStatus.STOPPED, WorkflowStatus.WAITING_USER, WorkflowStatus.FAILED}:
            raise ValueError(f"workflow is not resumable: {run.status.value}")
        return self.execute(run_id, approval=approval)

    def retry(self, run_id: str, *, approval: bool = False) -> WorkflowRun:
        run = self.get_run(run_id)
        for step in run.steps:
            if step.status is StepStatus.FAILED:
                step.status = StepStatus.READY
                step.error = ""
        run.error = ""
        run.status = WorkflowStatus.READY
        self._save_run(run)
        return self.execute(run_id, approval=approval)

    def reject(self, run_id: str, reason: str = "Conferma rifiutata dall'utente") -> WorkflowRun:
        """Reject a waiting human gate without executing its protected step."""
        run = self.get_run(run_id)
        for step in run.steps:
            if step.status is StepStatus.WAITING_USER:
                step.status = StepStatus.FAILED
                step.error = reason
                run.decisions.append({"step_id": step.step_id, "gate": step.gate.value, "decision": GateDecision.REJECTED.value, "message": reason, "at": datetime.now(UTC).isoformat()})
                break
        run.error = reason
        run.status = WorkflowStatus.FAILED
        return self._save_and_return(run)

    def rollback(self, run_id: str) -> WorkflowRun:
        run = self.get_run(run_id)
        run.status = WorkflowStatus.ROLLED_BACK
        run.warning = "Rollback marcato; gli artifact non vengono cancellati automaticamente"
        self._save_run(run)
        return run

    def artifacts_for(self, run_id: str) -> tuple[ArtifactRecord, ...]:
        return self.artifacts.list(run_id=run_id)

    def _execute_step(self, handler: StepHandler, step: WorkflowStep, run: WorkflowRun) -> StepResult:
        # Workflow templates may declare common inputs at run level while
        # allowing a step to override them.  Resolve after merging so every
        # handler receives a complete, typed input payload.
        values = dict(run.inputs)
        values.update(step.input)
        return handler(step, run, self._resolve(values, run))

    @staticmethod
    def _resolve(value: Any, run: WorkflowRun) -> Any:
        if isinstance(value, str):
            pattern = re.compile(r"\$\{([^}]+)\}")
            def payload_for(expression: str) -> Any:
                key = expression.split(".", 1)
                payload: Any = run.outputs.get(key[0], run.inputs.get(key[0], ""))
                if len(key) == 2 and isinstance(payload, dict):
                    payload = payload.get(key[1], "")
                return payload
            exact = pattern.fullmatch(value)
            if exact is not None:
                return payload_for(exact.group(1))
            def replace(match: re.Match[str]) -> str:
                return str(payload_for(match.group(1)))
            return pattern.sub(replace, value)
        if isinstance(value, dict):
            return {str(key): WorkflowEngine._resolve(item, run) for key, item in value.items()}
        if isinstance(value, list):
            return [WorkflowEngine._resolve(item, run) for item in value]
        return value

    @staticmethod
    def _condition(condition: str, run: WorkflowRun) -> bool:
        value = run.inputs.get(condition, run.outputs.get(condition))
        return bool(value) if value is not None else condition.casefold() not in {"false", "0", "no"}

    @staticmethod
    def _step_by_id(run: WorkflowRun, step_id: str) -> WorkflowStep:
        for step in run.steps:
            if step.step_id == step_id:
                return step
        raise KeyError(step_id)

    def _safe(self, value: str | Path) -> Path:
        candidate = Path(value)
        target = (self.workspace / candidate if not candidate.is_absolute() else candidate).resolve()
        if target != self.workspace and self.workspace not in target.parents:
            raise ValueError(f"path outside workflow workspace: {target}")
        return target

    def _read_text(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self._safe(str(values.get("path", "")))
        return StepResult({"path": str(target), "text": target.read_text(encoding=str(values.get("encoding", "utf-8"))), "size": target.stat().st_size})

    def _write_text(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self._safe(str(values.get("path", "")))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(values.get("content", "")), encoding="utf-8")
        return StepResult({"path": str(target), "size": target.stat().st_size}, (str(target),))

    def _compare_text(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        left = self._safe(str(values.get("left", "")))
        right = self._safe(str(values.get("right", "")))
        left_text, right_text = left.read_text(encoding="utf-8"), right.read_text(encoding="utf-8")
        return StepResult({"equal": left_text == right_text, "left": str(left), "right": str(right), "left_size": len(left_text), "right_size": len(right_text)})

    def _generate_markdown(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self._safe(str(values.get("path", "report.md")))
        target.parent.mkdir(parents=True, exist_ok=True)
        body = str(values.get("body", ""))
        target.write_text(f"# {values.get('title', 'LCO report')}\n\n{body}\n", encoding="utf-8")
        return StepResult({"path": str(target)}, (str(target),))

    def _generate_json(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self._safe(str(values.get("path", "report.json")))
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = values.get("payload", values)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return StepResult({"path": str(target)}, (str(target),))

    def _powershell(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self._safe(str(values.get("script", "")))
        result = ToolGovernance(target.parent).run_powershell(target, timeout_seconds=float(values.get("timeout_seconds", 60.0)))
        if result.status != "PASS":
            raise RuntimeError(result.error or result.stderr or "PowerShell non riuscito")
        artifacts = tuple(str(self._safe(item)) for item in result.files_changed if self._safe(item).is_file())
        return StepResult(result.as_dict(), artifacts)

    def _browser_readonly(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        """Navigate and extract a bounded page snapshot through the CDP worker."""
        from urllib.parse import urlparse

        from lco.automation import BrowserAction, BrowserActionType, BrowserPolicy, ChromeCdpWorker

        url = str(values.get("url", "")).strip()
        parsed = urlparse(url)
        host = parsed.hostname or ""
        if parsed.scheme not in {"http", "https"} or not host:
            raise ValueError("browser URL must be an HTTP(S) URL")
        configured = values.get("allowed_domains", ())
        if isinstance(configured, str):
            allowed: tuple[str, ...] = (configured,)
        elif isinstance(configured, (list, tuple)):
            allowed = tuple(str(item) for item in configured if str(item).strip())
        else:
            allowed = ()
        domains: tuple[str, ...] = allowed or (host,)
        state_dir = self.state_dir / "browser"
        worker = ChromeCdpWorker(
            BrowserPolicy(
                tuple(domains),
                state_dir,
                state_dir / "downloads",
                visible=bool(values.get("visible", False)),
                timeout_seconds=float(values.get("timeout_seconds", 30.0)),
            )
        )
        try:
            result = worker.execute(BrowserAction(BrowserActionType.OPEN, url=url))
            if result.status != "PASS":
                raise RuntimeError(result.error or "browser navigation failed")
            text = worker.page_text(max_chars=int(values.get("max_chars", 200_000)))
            output = {
                "url": result.url_after,
                "title": str(result.proof.get("title", "")),
                "text": text,
                "screenshot": result.screenshot_after,
                "duration_ms": result.duration_ms,
                "retries": result.retries,
            }
            source = Path(result.screenshot_after)
            evidence_dir = self.workspace / ".lco-artifacts" / _run.run_id
            evidence_dir.mkdir(parents=True, exist_ok=True)
            target = evidence_dir / f"{source.name}"
            shutil.copy2(source, target)
            output["screenshot"] = str(target)
            return StepResult(output, (str(target),), metadata={"browser": "CDP", "read_only": True})
        finally:
            worker.stop()

    def _sleep(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        seconds = max(0.0, float(values.get("seconds", 0.1)))
        time.sleep(seconds)
        return StepResult({"slept_seconds": seconds})

    def _stop_run(self, run: WorkflowRun) -> WorkflowRun:
        run.status = WorkflowStatus.STOPPED
        run.error = run.error or "stop richiesto dall'utente"
        for step in run.steps:
            if step.status is StepStatus.RUNNING:
                step.status = StepStatus.STOPPED
        return self._save_and_return(run)

    def _save_and_return(self, run: WorkflowRun) -> WorkflowRun:
        self._save_run(run)
        return run

    @staticmethod
    def _atomic_write(path: Path, payload: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
            # Windows can briefly hold the destination while an observer/indexer
            # reads it.  A short bounded retry preserves atomicity without
            # turning a transient sharing violation into a failed workflow.
            for attempt in range(5):
                try:
                    temp.replace(path)
                    return
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass

    def _save_run(self, run: WorkflowRun) -> None:
        self._atomic_write(self.run_dir / f"{run.run_id}.json", run.as_dict())
        if self.run_store is not None:
            product_status = {
                WorkflowStatus.PENDING: ProductRunStatus.PREPARING,
                WorkflowStatus.READY: ProductRunStatus.RUNNING,
                WorkflowStatus.RUNNING: ProductRunStatus.RUNNING,
                WorkflowStatus.WAITING_USER: ProductRunStatus.WAITING_TOOL,
                WorkflowStatus.VERIFYING: ProductRunStatus.VERIFYING,
                WorkflowStatus.COMPLETED: ProductRunStatus.COMPLETED,
                WorkflowStatus.STOPPED: ProductRunStatus.STOPPED,
                WorkflowStatus.ROLLED_BACK: ProductRunStatus.ROLLED_BACK,
                WorkflowStatus.FAILED: ProductRunStatus.ERROR,
            }.get(run.status)
            if product_status is not None:
                for record in self.run_store.list():
                    if record.metadata.get("workflow_run_id") == run.run_id:
                        self.run_store.update(record.run_id, status=product_status, phase=run.current_step_id, error=run.error, progress=1.0 if run.status is WorkflowStatus.COMPLETED else 0.0, artifacts=tuple(run.artifacts), retry_count=run.retry_count)
                        break


__all__ = ["StepHandler", "Verifier", "WorkflowEngine", "WorkflowPreview"]
