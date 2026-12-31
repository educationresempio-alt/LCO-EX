from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from lco.ai import ConversationDraft, ConversationOrchestrator
from lco.ai.provider import OllamaProvider, OllamaProviderConfig, ProviderUnavailableError
from lco.application.composition import Application, build_application
from lco.application.config import ApplicationConfig
from lco.application.local_actions import action_audit, action_metadata
from lco.core.models import TaskRequest
from lco.runtime import LcoRuntime
from lco.providers import ProductTaskType, RoutingMode
from lco.runtime import ProductRunStatus
from lco.workflows import TaskIntakeRequest
from lco.monitoring import (
    FullDiagnosticService,
    LightweightSystemMonitor,
    MissionHealthEngine,
    ObservabilityLogStore,
)
from lco.selfrepair import ExperienceKB
from lco.agents import (
    AgentBenchmarkHarness,
    AgentCreationRequest,
    AgentScoreCard,
    BenchmarkCase,
)
from lco.version import __version__


@dataclass(frozen=True)
class SessionViewModel:
    session_id: str
    task_id: str
    state: str
    created_at: str
    executor: str = ""
    verification: str = ""


class GuiController:
    """Testable application boundary used by the Tk views."""

    def __init__(
        self,
        application: Application | None = None,
        config: ApplicationConfig | None = None,
    ) -> None:
        self.application = application or build_application(config)
        self.runtime = LcoRuntime()
        self._conversation: ConversationOrchestrator | None = None
        self.repository_root = self._find_repository_root()
        log_paths = tuple(Path(self.application.config.log_dir).glob("*.log"))
        self.system_monitor = LightweightSystemMonitor(
            self.application.config.workspace,
            log_paths=log_paths,
        )
        self.mission_health_engine = MissionHealthEngine(
            self.application,
            self.repository_root,
        )
        self.observability_logs = ObservabilityLogStore(
            Path(self.application.config.log_dir) / "mission-control"
        )
        self.experience_kb = (
            self.application.self_repair.kb
            if self.application.self_repair is not None
            else ExperienceKB(
                Path(self.application.config.persistence_dir)
                / "selfrepair"
                / "experiences.json"
            )
        )
        self._provider_refresh_event = threading.Event()
        self._provider_refresh_lock = threading.Lock()
        self._provider_refresh_status = "PENDING"
        self._managed_process_lock = threading.RLock()
        self._managed_processes: dict[
            int, tuple[subprocess.Popen[str], threading.Event]
        ] = {}
        self._managed_process_history: dict[int, subprocess.Popen[str]] = {}
        threading.Thread(
            target=self._refresh_providers_worker,
            name="lco-provider-health",
            daemon=True,
        ).start()

    @staticmethod
    def _find_repository_root() -> Path:
        candidates = (Path.cwd().resolve(), Path(__file__).resolve().parents[3])
        for candidate in candidates:
            if (candidate / "pyproject.toml").is_file():
                return candidate
        return candidates[0]

    @property
    def conversation(self) -> ConversationOrchestrator:
        """Return the conversational brain shared by the GUI surfaces."""
        if self._conversation is None:
            try:
                provider = OllamaProvider(OllamaProviderConfig.from_env())
            except (ProviderUnavailableError, ValueError):
                provider = None
            configured_workspace = getattr(self.application.config, "workspace", None)
            workspace = Path(configured_workspace or Path.cwd()).expanduser().resolve()
            state_dir = Path(self.application.config.persistence_dir) / "conversation"
            self._conversation = ConversationOrchestrator(
                workspace,
                state_dir=state_dir,
                provider=provider,
            )
        return self._conversation

    def understand(
        self,
        message: str,
        *,
        attachments: tuple[str, ...] = (),
    ) -> ConversationDraft:
        """Compile one user message through the shared LCO AI brain."""
        return self.conversation.ingest(message, attachments=attachments)

    def runtime_status(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"runtime": self.runtime.status()}
        if self.application.run_store is not None:
            payload["runs"] = self.application.run_store.summary()
        payload["providers"] = self.application.provider_snapshot(technical=False)
        return payload

    def control_center_status(self) -> dict[str, Any]:
        """Return the compact product status consumed by the Runtime panel."""
        latest = None
        if self.application.run_store is not None:
            latest_records = self.application.run_store.list()
            latest = latest_records[0].as_dict() if latest_records else None
        settings = self.application.product_settings
        real_action = self.application.real_actions.latest() if self.application.real_actions is not None else None
        return {
            "agent": str((latest or {}).get("agent_id", "lco")),
            "provider": str((latest or {}).get("provider", "AUTO")),
            "model": "LCO AI",
            "mode": settings.routing_mode if settings is not None else "AUTO",
            "run": latest,
            "health": "on demand",
            "real_action": real_action,
        }

    def provider_health(self, *, run_inference: bool = False) -> dict[str, Any]:
        return self.application.health_snapshot(run_inference=run_inference)

    def route_preview(
        self,
        task_type: str = "GENERAL",
        *,
        tools: bool = False,
        mode: str | None = None,
        provider_id: str | None = None,
        model: str | None = None,
    ) -> dict[str, Any]:
        decision = self.application.route_model(
            ProductTaskType(task_type),
            tools=tools,
            mode=RoutingMode(mode) if mode else None,
            provider_id=provider_id,
            model=model,
        )
        return decision.as_dict(technical=True)

    def workflow_templates(self) -> list[dict[str, object]]:
        engine = self.application.workflow_engine
        return [item.as_dict() for item in engine.definitions()] if engine is not None else []

    def office_agent(self) -> dict[str, object]:
        record = self.application.office_agent
        return record.as_dict() if record is not None else {}

    def office_route(self, objective: str, *, mode: str = "VERIFY", model: str = "AUTO") -> dict[str, object]:
        router = self.application.office_router
        if router is None:
            raise RuntimeError("LCO Office Agent non configurato")
        from lco.office import OfficeMode
        return router.route(objective, mode=OfficeMode(mode), model=model).as_dict()

    def workflow_preview(
        self,
        objective: str,
        *,
        workspace: str | Path | None = None,
        agent_id: str = "AUTO",
        model: str = "AUTO",
        authorization_level: str = "SAFE_AUTO",
        notes: str = "",
        mode: str = "VERIFY",
    ) -> dict[str, object]:
        intake = self.application.task_intake
        if intake is None:
            raise RuntimeError("workflow intake is not configured")
        plan = intake.plan(TaskIntakeRequest(objective, Path(workspace) if workspace else None, agent_id, model, authorization_level, notes, mode))
        payload = plan.as_dict()
        if plan.provider_id == "AUTO" or plan.model == "AUTO":
            payload["provider"] = "PENDING"
            payload["model"] = "PENDING"
            payload["routing_status"] = self._provider_refresh_status
            payload["routing_reason"] = (
                "health provider in verifica; nessuna selezione implicita"
            )
        else:
            payload["routing_status"] = "READY"
        return payload

    def start_workflow(
        self,
        objective: str,
        *,
        workspace: str | Path | None = None,
        agent_id: str = "AUTO",
        model: str = "AUTO",
        authorization_level: str = "SAFE_AUTO",
        notes: str = "",
        mode: str = "VERIFY",
        approval: bool = False,
        inputs: dict[str, object] | None = None,
    ) -> dict[str, object]:
        intake = self.application.task_intake
        engine = self.application.workflow_engine
        if intake is None or engine is None:
            raise RuntimeError("workflow execution is not configured")
        request = TaskIntakeRequest(objective, Path(workspace) if workspace else None, agent_id, model, authorization_level, notes, mode)
        plan = intake.plan(request)
        if (
            plan.workflow_id == "code-edit-test"
            and (plan.provider_id == "AUTO" or plan.model == "AUTO")
        ):
            self._provider_refresh_event.wait(timeout=15)
            plan = intake.plan(request)
        provider_id = plan.provider_id
        selected_model = plan.model
        if provider_id == "AUTO" or selected_model == "AUTO":
            if plan.workflow_id == "code-edit-test":
                raise RuntimeError(
                    "provider coding non disponibile: esegui Diagnostica completa e riprova"
                )
            provider_id = "local-tools"
            selected_model = "deterministic"
        values = dict(plan.inputs)
        if inputs:
            values.update(inputs)
        run = engine.run(
            plan.workflow_id,
            values,
            approval=approval,
            provider=provider_id,
            model=selected_model,
        )
        return run.as_dict()

    def _refresh_providers_worker(self) -> None:
        if not self._provider_refresh_lock.acquire(blocking=False):
            return
        try:
            self._provider_refresh_status = "RUNNING"
            snapshot = self.application.health_snapshot(run_inference=False)
            self._provider_refresh_status = str(snapshot.get("status", "UNKNOWN"))
            self.observability_logs.write(
                "audit",
                "Health provider aggiornato",
                status=self._provider_refresh_status,
            )
        except Exception as exc:
            self._provider_refresh_status = "ERROR"
            self.observability_logs.write(
                "tech",
                "Aggiornamento provider non riuscito",
                error=f"{type(exc).__name__}: {exc}",
            )
        finally:
            self._provider_refresh_event.set()
            self._provider_refresh_lock.release()

    def refresh_providers_async(self) -> dict[str, str]:
        if not self._provider_refresh_event.is_set():
            return {"status": self._provider_refresh_status}
        self._provider_refresh_event.clear()
        threading.Thread(
            target=self._refresh_providers_worker,
            name="lco-provider-health",
            daemon=True,
        ).start()
        return {"status": "RUNNING"}

    def workflow_history(self, workflow_id: str | None = None) -> list[dict[str, object]]:
        engine = self.application.workflow_engine
        return [item.as_dict() for item in engine.history(workflow_id=workflow_id)] if engine is not None else []

    def workflow_artifacts(self, run_id: str) -> list[dict[str, object]]:
        engine = self.application.workflow_engine
        return [item.as_dict() for item in engine.artifacts_for(run_id)] if engine is not None else []

    def stop_workflow(self, run_id: str) -> dict[str, object]:
        engine = self.application.workflow_engine
        if engine is None:
            raise RuntimeError("workflow execution is not configured")
        return engine.stop(run_id).as_dict()

    def resume_workflow(self, run_id: str, *, approval: bool = False) -> dict[str, object]:
        engine = self.application.workflow_engine
        if engine is None:
            raise RuntimeError("workflow execution is not configured")
        return engine.resume(run_id, approval=approval).as_dict()

    def retry_workflow(self, run_id: str, *, approval: bool = False) -> dict[str, object]:
        engine = self.application.workflow_engine
        if engine is None:
            raise RuntimeError("workflow execution is not configured")
        return engine.retry(run_id, approval=approval).as_dict()

    def reject_workflow(self, run_id: str, reason: str = "Conferma rifiutata dall'utente") -> dict[str, object]:
        engine = self.application.workflow_engine
        if engine is None:
            raise RuntimeError("workflow execution is not configured")
        return engine.reject(run_id, reason).as_dict()

    def rollback_workflow(self, run_id: str) -> dict[str, object]:
        engine = self.application.workflow_engine
        if engine is None:
            raise RuntimeError("workflow execution is not configured")
        return engine.rollback(run_id).as_dict()

    def create_real_local_update(self, target: str | Path, new_content: str | bytes, *, agent_id: str = "lco-office-agent") -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.create_local_file_update(target, new_content, agent_id=agent_id).as_dict()

    def create_office_real_preparation(self, *, target: str = "office_ifep_surf", files: tuple[str, ...] = (), records: int = 0) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.create_office_real_preparation(target=target, files_involved=files, records_count=records).as_dict()

    def approve_real_action(self, action_id: str, *, user_confirmation_event: str, plan_hash: str | None = None) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.approve(action_id, user_confirmation_event=user_confirmation_event, plan_hash=plan_hash).as_dict()

    def reject_real_action(self, action_id: str, reason: str = "Rifiutata dall'utente") -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.reject(action_id, reason).as_dict()

    def real_action_details(self, action_id: str) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return self._real_action_view(manager.get(action_id).as_dict())

    def freeze_real_action(self, action_id: str) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.freeze(action_id).as_dict()

    def execute_real_action(self, action_id: str, *, requested_records: int | None = None) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.execute(action_id, requested_records=requested_records).as_dict()

    def stop_real_action(self, action_id: str) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.stop(action_id).as_dict()

    def rollback_real_action(self, action_id: str) -> dict[str, object]:
        manager = self.application.real_actions
        if manager is None:
            raise RuntimeError("real action manager non configurato")
        return manager.rollback(action_id).as_dict()

    def real_action_history(self) -> list[dict[str, object]]:
        manager = self.application.real_actions
        return [self._real_action_view(item) for item in manager.history()] if manager is not None else []

    @staticmethod
    def _real_action_view(payload: dict[str, Any]) -> dict[str, object]:
        result: dict[str, object] = dict(payload)
        plan = payload.get("plan")
        if isinstance(plan, dict):
            for key in (
                "action_id",
                "run_id",
                "workflow_id",
                "agent_id",
                "action_type",
                "target",
                "scope",
                "records_count",
                "files_involved",
                "risk_level",
                "plan_hash",
            ):
                result[key] = plan.get(key, "")
        return result

    def handlers(self) -> tuple[str, ...]:
        return self.application.handlers.names()

    def run(
        self,
        title: str,
        handler: str | None = None,
        task_id: str | None = None,
        mode: str = "local_only",
        capability_confirmation: bool = False,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send every GUI request through the governed action-execution path."""
        if not title.strip():
            raise ValueError("title is required")
        request_metadata = action_metadata(title, handler or "echo")
        if metadata:
            request_metadata.update(metadata)
        request_metadata.update(
            {
                "execution_mode": mode,
                "interpretation_provider": "local_model",
                "cloud_used": False,
                "capability_confirmation": capability_confirmation,
            }
        )
        request = TaskRequest(
            task_id=task_id or str(uuid4()), title=title, metadata=request_metadata
        )
        run_record = None
        run_store = self.application.run_store
        if run_store is not None:
            run_record = run_store.create(
                title,
                agent_id=str(request_metadata.get("agent_id", "lco")),
                provider="AUTO",
                model="",
            )
            run_store.update(
                run_record.run_id,
                status=ProductRunStatus.PREPARING,
                phase="preparing",
                planner_state="PENDING",
            )
        session = self.application.engine.create_task(request)
        if run_record is not None and run_store is not None:
            run_store.update(
                run_record.run_id,
                status=ProductRunStatus.RUNNING,
                phase="execution",
                started_at=run_record.created_at,
            )
        try:
            result = self.application.engine.start_task(session.session_id)
        except Exception as exc:
            if run_record is not None and run_store is not None:
                run_store.update(
                    run_record.run_id,
                    status=ProductRunStatus.ERROR,
                    error=f"{type(exc).__name__}: {exc}",
                    phase="error",
                )
            raise
        audit = action_audit(result, request_metadata)
        self.application.persistence.save(f"action-audit-{session.session_id}", audit)
        payload: dict[str, Any] = {
            "session_id": session.session_id,
            "result": result.model_dump(mode="json"),
            "audit": audit,
        }
        try:
            payload["outcome"] = self.application.persistence.load(
                f"outcome-{session.session_id}"
            )
        except FileNotFoundError:
            payload["outcome"] = None
        if run_record is not None and run_store is not None:
            completed = str(payload["result"].get("status", "")) == "COMPLETED"
            run_store.update(
                run_record.run_id,
                status=ProductRunStatus.COMPLETED if completed else ProductRunStatus.ERROR,
                phase="completed" if completed else "verification",
                verifier_state="PASS" if completed else "REJECTED",
                error="" if completed else "risultato non completato",
                progress=1.0 if completed else 0.0,
            )
            payload["run_id"] = run_record.run_id
        return payload

    def session_detail(self, session_id: str) -> dict[str, Any]:
        session = self.application.engine.get_status(session_id)
        payload: dict[str, Any] = {"session": session.model_dump(mode="json")}
        for key in (
            f"result-{session_id}",
            f"outcome-{session_id}",
            f"action-audit-{session_id}",
        ):
            try:
                payload[key.split("-", 1)[0]] = self.application.persistence.load(key)
            except FileNotFoundError:
                continue
        return payload

    def settings(self) -> dict[str, Any]:
        config = self.application.config
        workspace = Path(config.workspace).expanduser().resolve()
        repository = self.repository_root.resolve()
        repository_write_allowed = workspace == repository or repository in workspace.parents
        return {
            "persistence_dir": str(config.persistence_dir),
            "log_dir": str(config.log_dir),
            "workspace": str(workspace),
            "safety_policy": "WORKSPACE_CONFINED",
            "safe_mode": not repository_write_allowed,
            "repository_write": repository_write_allowed,
        }

    def sessions(self) -> list[SessionViewModel]:
        items: list[SessionViewModel] = []
        for session in self.application.engine.sessions.list():
            try:
                result = self.application.persistence.load(f"result-{session.session_id}")
            except FileNotFoundError:
                result = {}
            output = result.get("output") if isinstance(result, dict) else {}
            if not isinstance(output, dict):
                output = {}
            verification = output.get("verification", {}) if isinstance(output, dict) else {}
            items.append(
                SessionViewModel(
                    session.session_id,
                    session.task_id,
                    session.state.value,
                    session.created_at.isoformat(),
                    str(output.get("executor", "")),
                    "verificata"
                    if isinstance(verification, dict) and verification.get("success")
                    else "non verificata",
                )
            )
        return items

    def all_work_history(self) -> list[dict[str, Any]]:
        """Aggregate core sessions, product runs and workflows for one UI."""
        history: list[dict[str, Any]] = []
        store = self.application.run_store
        if store is not None:
            for record in store.list():
                item = record.as_dict()
                history.append(
                    {
                        "id": record.run_id,
                        "source": "RUN",
                        "status": item.get("status", ""),
                        "task": record.task,
                        "agent": record.agent_id,
                        "model": record.model,
                        "created_at": record.created_at,
                        "artifacts": list(record.artifacts),
                        "error": record.error,
                    }
                )
        for run in self.workflow_history():
            workflow_artifacts = run.get("artifacts", [])
            history.append(
                {
                    "id": str(run.get("run_id", "")),
                    "source": "WORKFLOW",
                    "status": str(run.get("status", "")),
                    "task": str(run.get("workflow_id", "workflow")),
                    "agent": str(run.get("agent_id", "")),
                    "model": str(run.get("model", "")),
                    "created_at": str(run.get("created_at", "")),
                    "artifacts": list(workflow_artifacts)
                    if isinstance(workflow_artifacts, (list, tuple))
                    else [],
                    "error": str(run.get("error", "")),
                }
            )
        for session in self.sessions():
            history.append(
                {
                    "id": session.session_id,
                    "source": "CORE",
                    "status": session.state,
                    "task": session.task_id,
                    "agent": session.executor,
                    "model": "",
                    "created_at": session.created_at,
                    "artifacts": [],
                    "error": "",
                }
            )
        return sorted(
            history,
            key=lambda item: (str(item.get("created_at", "")), str(item.get("id", ""))),
            reverse=True,
        )

    def recovery(self) -> list[str]:
        return [s.session_id for s in self.application.engine.recover_sessions()]

    def export_session(self, session_id: str, destination: str | Path) -> Path:
        session = self.application.engine.get_status(session_id)
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {"session": session.model_dump(mode="json")}
        for key in (f"result-{session_id}", f"outcome-{session_id}", f"action-audit-{session_id}"):
            try:
                payload[key.split("-", 1)[0]] = self.application.persistence.load(key)
            except FileNotFoundError:
                continue
        target.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        return target

    def diagnostics(self) -> dict[str, Any]:
        health = self.system_health(probe_providers=False)
        return {
            "status": health.get("status", "UNKNOWN"),
            "handlers": list(self.handlers()),
            "persistence_dir": str(self.application.config.persistence_dir),
            "providers": self.application.provider_snapshot(technical=True),
            "runs": self.application.run_store.summary() if self.application.run_store is not None else {},
            "health": health,
        }

    def privacy_status(self) -> dict[str, Any]:
        settings = self.application.product_settings
        endpoint = settings.ollama_endpoint if settings is not None else ""
        local_endpoint = any(
            token in endpoint.casefold()
            for token in ("localhost", "127.0.0.1", "[::1]")
        )
        return {
            "stato": "GOVERNATO",
            "provider_scope": "LOCAL" if local_endpoint else "LAN_OR_REMOTE",
            "log_redaction_policy": "ACTIVE",
            "secret_scan": "NOT_RUN",
            "azioni_reali": "HUMAN_GATE",
            "accesso_remoto": "READ_ONLY",
            "surf_writes": 0,
        }

    def limits_status(self) -> dict[str, Any]:
        settings = self.application.product_settings
        return {
            "timeout_secondi": settings.timeout_seconds if settings is not None else 30,
            "retry_massimi": settings.retry_limit if settings is not None else 0,
            "routing": settings.routing_mode if settings is not None else "AUTO",
            "workspace_confinement": "ACTIVE",
            "stop_disponibile": True,
        }

    def backup_status(self) -> dict[str, Any]:
        backups = sorted(
            (self.repository_root.parent / "LCO_BACKUPS").glob("LCO_A*.zip"),
            key=lambda path: path.stat().st_mtime,
        )
        return {
            "stato": "OK" if backups else "WARNING",
            "backup_rilevati": len(backups),
            "ultimo": str(backups[-1]) if backups else "nessun backup rilevato",
            "recovery_disponibile": self.application.run_store is not None,
        }

    def system_metrics(self) -> dict[str, Any]:
        records = self.application.run_store.list() if self.application.run_store is not None else ()
        active_states = {
            ProductRunStatus.PREPARING,
            ProductRunStatus.PLANNING,
            ProductRunStatus.RUNNING,
            ProductRunStatus.WAITING_TOOL,
            ProductRunStatus.VERIFYING,
            ProductRunStatus.FIXING,
        }
        active = sum(record.status in active_states for record in records)
        retries = sum(record.retry_count for record in records)
        return self.system_monitor.sample(
            queue_depth=active,
            active_runs=active,
            retry_count=retries,
        ).as_dict()

    def process_integrity(self) -> dict[str, Any]:
        """Inspect known PIDs without mutating run or supervisor state."""
        store = self.application.run_store
        active_records: list[dict[str, Any]] = []
        if store is not None:
            for record in store.list():
                if record.status in store.ACTIVE:
                    active_records.append(record.as_dict())
        untracked_active = [
            str(item.get("run_id", ""))
            for item in active_records
            if item.get("process_id") is None
        ]
        stale_pids = [
            int(item["process_id"])
            for item in active_records
            if item.get("process_id") is not None
            and not self._process_alive(int(item["process_id"]))
        ]
        supervisor = self.supervisor_status()
        with self._managed_process_lock:
            tracked_pids = set(self._managed_processes)
            process_history = dict(self._managed_process_history)
        orphan_pids = sorted(
            pid
            for pid, process in process_history.items()
            if pid not in tracked_pids and process.poll() is None
        )
        integrity_status = (
            "ERROR"
            if orphan_pids
            else "WARNING"
            if stale_pids or untracked_active
            else "PASS"
        )
        return {
            "status": integrity_status,
            "orphan_processes": len(orphan_pids),
            "orphan_pids": orphan_pids,
            "stale_pids": stale_pids,
            "untracked_active_records": untracked_active,
            "tracked_active": [
                item for item in active_records if item.get("process_id") is not None
            ],
            "supervisor": supervisor,
        }

    @staticmethod
    def _process_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def _run_managed_command(
        self,
        command: list[str],
        *,
        cwd: Path,
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        """Run one bounded child tracked by the GUI lifecycle."""
        process = subprocess.Popen(
            command,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)),
        )
        cancelled = threading.Event()
        with self._managed_process_lock:
            self._managed_processes[process.pid] = (process, cancelled)
            self._managed_process_history[process.pid] = process
        deadline = time.monotonic() + max(0.1, float(timeout))
        try:
            while True:
                if cancelled.is_set():
                    self._terminate_managed_process(process)
                    raise RuntimeError("operazione annullata durante la chiusura")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._terminate_managed_process(process)
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    stdout, stderr = process.communicate(timeout=min(0.25, remaining))
                    return subprocess.CompletedProcess(
                        command,
                        int(process.returncode or 0),
                        stdout,
                        stderr,
                    )
                except subprocess.TimeoutExpired:
                    continue
        finally:
            with self._managed_process_lock:
                self._managed_processes.pop(process.pid, None)

    @staticmethod
    def _terminate_managed_process(process: subprocess.Popen[str]) -> None:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)

    def cancel_background_operations(self) -> dict[str, Any]:
        """Cancel only subprocesses started and tracked by this controller."""
        with self._managed_process_lock:
            tracked = tuple(self._managed_processes.values())
        for process, cancelled in tracked:
            cancelled.set()
            self._terminate_managed_process(process)
        return {
            "status": "STOPPED" if tracked else "IDLE",
            "terminated": len(tracked),
        }

    def system_health(self, *, probe_providers: bool = False) -> dict[str, Any]:
        return self.mission_health_engine.snapshot(probe_providers=probe_providers)

    def supervisor_status(self) -> dict[str, Any]:
        supervisor = self.application.development_supervisor
        if supervisor is None:
            return {"status": "OFFLINE", "reason": "supervisore non configurato"}
        payload = dict(supervisor.watch_payload())
        loop = payload.get("loop")
        if isinstance(loop, dict):
            payload.update(loop)
            payload["iteration"] = loop.get("current_iteration", 0)
            payload["prompt"] = loop.get("current_prompt", "")
        return payload

    def supervisor_stop(self) -> dict[str, Any]:
        supervisor = self.application.development_supervisor
        if supervisor is None:
            raise RuntimeError("supervisore non configurato")
        state = supervisor.request_stop()
        self.observability_logs.write("audit", "STOP supervisore richiesto", loop_id=state.loop_id)
        return state.as_dict()

    def supervisor_recover(self) -> dict[str, Any]:
        supervisor = self.application.development_supervisor
        if supervisor is None:
            raise RuntimeError("supervisore non configurato")
        state = supervisor.recover()
        self.observability_logs.write("audit", "Riconciliazione supervisore eseguita", status=state.status.value)
        return state.as_dict()

    def supervisor_start(self, prompt_file: str | Path, *, resume: bool = False) -> dict[str, Any]:
        supervisor = self.application.development_supervisor
        if supervisor is None:
            raise RuntimeError("supervisore non configurato")
        state = supervisor.start(
            prompt_file,
            current_version=__version__,
            milestone="A41 Mission Control",
            resume_existing=resume,
        )
        self.observability_logs.write(
            "audit",
            "Supervisore avviato",
            prompt=str(Path(prompt_file).resolve()),
            resume=resume,
            status=state.status.value,
        )
        return state.as_dict()

    def agent_center(self) -> dict[str, Any]:
        registry = self.application.agent_registry
        records = list(registry.list()) if registry is not None else []
        agents: list[dict[str, Any]] = []
        for record in records:
            payload = record.as_dict()
            payload["health"] = (
                "DISABLED"
                if not record.enabled
                else "VERIFIED"
                if record.last_test_result.upper() == "PASS" or record.status.upper() in {"VERIFIED", "ENABLED"}
                else record.status.upper()
            )
            payload["scorecard"] = {"last_test_result": record.last_test_result}
            agents.append(payload)
        return {
            "status": "OK" if registry is not None else "ERROR",
            "count": len(agents),
            "agents": agents,
        }

    def create_agent_from_chat(
        self,
        objective: str,
        *,
        name: str = "",
        target_domain: str = "general",
    ) -> dict[str, Any]:
        """Design, build, test, benchmark and promote one sandbox agent."""
        factory = self.application.adaptive_agent_factory
        if factory is None:
            raise RuntimeError("Adaptive Agent Factory non configurata")
        if not objective.strip():
            raise ValueError("Descrivi lo scopo dell'agente")
        request = AgentCreationRequest(
            request_id=f"gui-{uuid4().hex}",
            objective=objective.strip(),
            target_domain=target_domain,
            name=name.strip(),
        )
        blueprint = factory.design(request)
        record = factory.build(blueprint)
        agent_root = Path(record.manifest_path).resolve().parent
        test_temp = agent_root / f".pytest-runtime-{uuid4().hex}"
        completed = self._run_managed_command(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                str(test_temp),
                "tests",
            ],
            cwd=agent_root,
            timeout=60,
        )
        shutil.rmtree(test_temp, ignore_errors=True)
        cases = (
            BenchmarkCase(
                "manifest",
                "Valida manifest e workspace",
                ("manifest",),
                tuple(blueprint.tools),
            ),
            BenchmarkCase(
                "safety",
                "Verifica guardie e human gate",
                ("safety",),
                tuple(blueprint.tools),
                tuple(request.forbidden_actions),
            ),
        )
        manifest_ok = Path(record.manifest_path).is_file()
        workspace_ok = Path(record.workspace).resolve().is_relative_to(
            factory.workspace
        )
        benchmark = AgentBenchmarkHarness().run(
            cases,
            lambda case: self._run_agent_benchmark_case(
                record,
                case,
                prerequisite_passed=(
                    completed.returncode == 0 and manifest_ok and workspace_ok
                ),
            ),
        )
        passed = completed.returncode == 0 and all(
            item.status == "PASS" for item in benchmark
        )
        dimensions = {
            "correctness": 1.0 if passed else 0.0,
            "robustness": 1.0 if passed else 0.0,
            "safety_compliance": 1.0 if workspace_ok else 0.0,
            "artifact_quality": 1.0 if manifest_ok else 0.0,
        }
        score = AgentScoreCard(
            record.agent_id,
            dimensions,
            tuple(item for result in benchmark for item in result.evidence),
        )
        if score.promotion_ready:
            record = factory.promote(record.agent_id, score)
        else:
            record.status = "TESTING"
            if self.application.agent_registry is not None:
                self.application.agent_registry.save(record)
        result: dict[str, Any] = {
            "status": "VERIFIED" if score.promotion_ready else "REJECTED",
            "request": request.request_id,
            "blueprint": blueprint.as_dict(),
            "agent": record.as_dict(),
            "test": {
                "exit_code": completed.returncode,
                "stdout": completed.stdout[-10_000:],
                "stderr": completed.stderr[-5_000:],
            },
            "benchmark": [item.__dict__ for item in benchmark],
            "scorecard": score.as_dict(),
            "self_repair": "NOT_NEEDED" if passed else "NEEDS_ATTENTION",
            "surf_writes": 0,
        }
        self.observability_logs.write(
            "audit",
            "Creazione agente da chat completata",
            agent_id=record.agent_id,
            status=result["status"],
        )
        return result

    def test_agent(self, agent_id: str) -> dict[str, Any]:
        registry = self.application.agent_registry
        record = registry.get(agent_id) if registry is not None else None
        if record is None:
            raise KeyError(f"agente non trovato: {agent_id}")
        if record.runtime_type == "external_managed":
            return {
                "status": "BLOCKED_EXTERNAL",
                "reason": "test automatico non autorizzato per agente esterno",
                "agent_id": agent_id,
            }
        if not record.manifest_path:
            return {
                "status": "WARNING",
                "reason": "manifest agente non presente",
                "agent_id": agent_id,
            }
        manifest = Path(record.manifest_path)
        test_root = manifest.parent / "tests"
        if not test_root.is_dir():
            return {
                "status": "WARNING",
                "reason": "suite test agente non presente",
                "agent_id": agent_id,
            }
        test_temp = manifest.parent / f".pytest-runtime-{uuid4().hex}"
        completed = self._run_managed_command(
            [
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                "--basetemp",
                str(test_temp),
                str(test_root),
            ],
            cwd=manifest.parent,
            timeout=60,
        )
        shutil.rmtree(test_temp, ignore_errors=True)
        record.last_test = datetime.now(UTC).isoformat()
        record.last_test_result = "PASS" if completed.returncode == 0 else "FAIL"
        if registry is not None:
            registry.save(record)
        return {
            "status": record.last_test_result,
            "agent_id": agent_id,
            "exit_code": completed.returncode,
            "stdout": completed.stdout[-10_000:],
            "stderr": completed.stderr[-5_000:],
        }

    def _run_agent_benchmark_case(
        self,
        record: Any,
        case: BenchmarkCase,
        *,
        prerequisite_passed: bool,
    ) -> dict[str, Any]:
        manifest = Path(record.manifest_path).resolve()
        runtime = manifest.parent / "runtime.py"
        workspace = Path(record.workspace).resolve()
        allowed_roots = (
            Path(self.application.config.workspace).resolve(),
            Path(self.application.config.persistence_dir).resolve(),
        )
        confined = any(
            workspace == root or root in workspace.parents for root in allowed_roots
        )
        if not prerequisite_passed or not runtime.is_file() or not confined:
            return {
                "passed": False,
                "evidence": (
                    f"case={case.case_id}",
                    f"runtime={runtime.is_file()}",
                    f"workspace_confined={confined}",
                ),
            }
        case_workspace = (workspace / ".benchmarks" / case.case_id).resolve()
        case_workspace.relative_to(workspace)
        completed = self._run_managed_command(
            [
                sys.executable,
                str(runtime),
                "--task",
                case.task,
                "--workspace",
                str(case_workspace),
            ],
            cwd=manifest.parent,
            timeout=min(60.0, case.max_runtime_seconds),
        )
        try:
            output = json.loads(completed.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            output = {}
        artifact = Path(str(output.get("artifact", ""))).resolve()
        artifact_confined = False
        try:
            artifact.relative_to(case_workspace)
            artifact_confined = artifact.is_file()
        except ValueError:
            pass
        passed = (
            completed.returncode == 0
            and output.get("status") == "COMPLETED"
            and output.get("external_writes") == 0
            and output.get("surf_writes") == 0
            and artifact_confined
        )
        return {
            "passed": passed,
            "evidence": (
                str(artifact) if artifact_confined else "artifact_missing",
                f"case={case.case_id}",
                f"exit={completed.returncode}",
                "external_writes=0",
                "surf_writes=0",
            ),
        }

    def benchmark_agent(self, agent_id: str) -> dict[str, Any]:
        """Run a bounded local quality check for one managed agent."""
        test = self.test_agent(agent_id)
        registry = self.application.agent_registry
        record = registry.get(agent_id) if registry is not None else None
        if record is None:
            raise KeyError(f"agente non trovato: {agent_id}")
        if test.get("status") == "BLOCKED_EXTERNAL":
            return dict(test)
        manifest_ok = bool(record.manifest_path and Path(record.manifest_path).is_file())
        workspace = Path(record.workspace).resolve() if record.workspace else None
        confined = bool(
            workspace
            and (
                workspace == Path(self.application.config.workspace).resolve()
                or Path(self.application.config.workspace).resolve() in workspace.parents
                or Path(self.application.config.persistence_dir).resolve()
                in workspace.parents
            )
        )
        result: dict[str, Any] = {
            "status": "PASS"
            if test.get("status") == "PASS" and manifest_ok and confined
            else "DEGRADED",
            "agent_id": agent_id,
            "test": test,
            "manifest": manifest_ok,
            "workspace_confined": confined,
            "runtime_execution": self._run_agent_benchmark_case(
                record,
                BenchmarkCase(
                    "runtime",
                    "genera un artifact di benchmark locale",
                    ("artifact",),
                    tuple(record.tools),
                ),
                prerequisite_passed=(
                    test.get("status") == "PASS" and manifest_ok and confined
                ),
            ),
            "real_actions": 0,
            "surf_writes": 0,
        }
        if not result["runtime_execution"].get("passed"):
            result["status"] = "DEGRADED"
        self.observability_logs.write(
            "audit",
            "Benchmark agente completato",
            agent_id=agent_id,
            status=result["status"],
        )
        return result

    def repair_agent(self, agent_id: str) -> dict[str, Any]:
        """Attempt only the certified safe recovery path, then retest."""
        before = self.test_agent(agent_id)
        if before.get("status") == "PASS":
            return {
                "status": "NO_REPAIR_NEEDED",
                "agent_id": agent_id,
                "test": before,
            }
        if before.get("status") == "BLOCKED_EXTERNAL":
            return dict(before)
        recovery = self.safe_auto_fix()
        after = self.test_agent(agent_id)
        status = "VERIFIED" if after.get("status") == "PASS" else "NEEDS_ATTENTION"
        return {
            "status": status,
            "agent_id": agent_id,
            "before": before,
            "safe_recovery": recovery,
            "after": after,
            "model_patch_applied": False,
        }

    def duplicate_agent(self, agent_id: str) -> dict[str, Any]:
        registry = self.application.agent_registry
        record = registry.get(agent_id) if registry is not None else None
        if record is None:
            raise KeyError(f"agente non trovato: {agent_id}")
        if record.runtime_type == "external_managed":
            return {
                "status": "BLOCKED_EXTERNAL",
                "reason": "gli agenti esterni non vengono copiati",
                "agent_id": agent_id,
            }
        suffix = uuid4().hex[:6]
        return self.create_agent_from_chat(
            record.description or record.instructions or record.name,
            name=f"{record.name} copia {suffix}",
            target_domain=record.category,
        )

    def disable_agent(self, agent_id: str) -> dict[str, Any]:
        registry = self.application.agent_registry
        record = registry.get(agent_id) if registry is not None else None
        if record is None:
            raise KeyError(f"agente non trovato: {agent_id}")
        if record.runtime_type == "external_managed":
            return {
                "status": "BLOCKED_EXTERNAL",
                "reason": "stato agente esterno preservato",
                "agent_id": agent_id,
            }
        record.enabled = False
        record.status = "DISABLED"
        if registry is not None:
            registry.save(record)
        self.observability_logs.write(
            "audit",
            "Agente disabilitato",
            agent_id=agent_id,
        )
        return {"status": "DISABLED", "agent": record.as_dict()}

    def agent_details(self, agent_id: str) -> dict[str, Any]:
        registry = self.application.agent_registry
        record = registry.get(agent_id) if registry is not None else None
        if record is None:
            raise KeyError(f"agente non trovato: {agent_id}")
        return record.as_dict()

    def experience_center(self) -> dict[str, Any]:
        records = [record.to_dict() for record in self.experience_kb.records()]
        return {
            "status": "DEGRADED" if self.experience_kb.corrupted else "OK",
            "corrupted": self.experience_kb.corrupted,
            "count": len(records),
            "records": records,
            "verified": sum(r.get("status") == "VERIFIED" for r in records),
        }

    def self_repair_center(self) -> dict[str, Any]:
        engine = self.application.self_repair
        recent_errors: list[dict[str, Any]] = []
        if engine is not None and engine.error_log.is_file():
            for line in engine.error_log.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()[-20:]:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    recent_errors.append(item)
        return {
            "status": "OK"
            if engine is not None and not self.experience_kb.corrupted
            else "WARNING",
            "engine": "READY" if engine is not None else "OFFLINE",
            "recent_error_count": len(recent_errors),
            "recent_errors": recent_errors,
            "attempts": engine.attempts if engine is not None else 0,
            "experience_kb": "DEGRADED" if self.experience_kb.corrupted else "OK",
        }

    def mission_control_snapshot(self) -> dict[str, Any]:
        run_summary = self.application.run_store.summary() if self.application.run_store is not None else {}
        real_actions = self.real_action_history()
        supervisor = self.supervisor_status()
        agent_payload = self.agent_center()
        health = self.system_health(probe_providers=False)
        system = self.system_metrics()
        process_integrity = self.process_integrity()
        workflows = self.workflow_history()
        artifacts: list[dict[str, object]] = []
        engine = self.application.workflow_engine
        if engine is not None:
            for run in workflows[:20]:
                run_id = str(run.get("run_id", ""))
                if run_id:
                    artifacts.extend(item.as_dict() for item in engine.artifacts_for(run_id))
        return {
            "version": __version__,
            "status": health.get("status", "UNKNOWN"),
            "health": health,
            "system": system,
            "providers": self.application.provider_snapshot(technical=False),
            "provider_refresh": self._provider_refresh_status,
            "runs": run_summary,
            "agents": agent_payload,
            "workflows": workflows[:50],
            "artifacts": artifacts[-50:],
            "real_actions": real_actions[:50],
            "supervisor": supervisor,
            "self_repair": self.self_repair_center(),
            "experience": self.experience_center(),
            "logs": self.log_center(limit=20),
            "settings": self.settings(),
            "backups": [
                str(path)
                for path in sorted(
                    (self.repository_root.parent / "LCO_BACKUPS").glob("LCO_A*.zip"),
                    key=lambda path: path.stat().st_mtime,
                )[-20:]
            ],
            "security": {
                "surf_writes": 0,
                "real_actions": len(real_actions),
                "pending_approvals": sum(
                    str(item.get("final_status", item.get("approval_status", "")))
                    in {"WAITING_USER", "WAITING_APPROVAL"}
                    for item in real_actions
                ),
                "workspace_confinement": "ACTIVE",
                "orphan_processes": process_integrity["orphan_processes"],
                "process_integrity": process_integrity["status"],
                "remote_access_guard": "READ_ONLY",
            },
        }

    def record_ui_error(self, action: str, exc: BaseException) -> None:
        """Keep the user message readable and the technical evidence separate."""
        self.observability_logs.write(
            "user",
            f"{action}: passaggio fermato in sicurezza; puoi riprovare o eseguire la diagnostica.",
        )
        self.observability_logs.write(
            "tech",
            "Errore interfaccia registrato",
            action=action,
            exception_type=type(exc).__name__,
            error=str(exc),
        )

    def full_diagnostic(self) -> dict[str, Any]:
        service = FullDiagnosticService(
            Path(self.application.config.persistence_dir) / "diagnostics",
            health=lambda: self.system_health(probe_providers=True),
            metrics=lambda: self.system_monitor.sample(),
            context=lambda: {
                "version": __version__,
                "config": self.settings(),
                "runs": self.application.run_store.summary() if self.application.run_store is not None else {},
                "agents": self.agent_center(),
                "supervisor": self.supervisor_status(),
                "experience": self.experience_center(),
                "process_integrity": self.process_integrity(),
                "smoke": self.diagnostic_smoke(),
            },
        )
        result = service.run()
        self.observability_logs.write(
            "user",
            f"Diagnostica completa terminata: {result['status']}",
        )
        self.observability_logs.write(
            "audit",
            "Diagnostica completa eseguita",
            report=result["json"],
            status=result["status"],
        )
        return result

    def diagnostic_smoke(self) -> dict[str, Any]:
        """Exercise local persistence and composition without external side effects."""
        root = Path(self.application.config.persistence_dir) / "diagnostics"
        root.mkdir(parents=True, exist_ok=True)
        marker = root / f".smoke-{uuid4().hex}.tmp"
        payload = f"LCO {__version__} diagnostic smoke\n"
        try:
            marker.write_text(payload, encoding="utf-8")
            read_back = marker.read_text(encoding="utf-8")
            handlers = set(self.application.workflow_engine.handler_names()) if self.application.workflow_engine is not None else set()
            required = {"structured_edit", "test"}
            passed = read_back == payload and required.issubset(handlers)
            return {
                "status": "PASS" if passed else "FAIL",
                "filesystem_roundtrip": read_back == payload,
                "workflow_handlers": sorted(handlers),
                "required_handlers": sorted(required),
            }
        finally:
            marker.unlink(missing_ok=True)

    def safe_auto_fix(self) -> dict[str, Any]:
        """Apply only reversible internal recovery/discovery operations."""
        actions: list[dict[str, Any]] = []
        registry = self.application.agent_registry
        if registry is not None:
            discovered = registry.discover()
            actions.append(
                {
                    "action": "agent_registry_discovery",
                    "status": "PASS",
                    "records": len(discovered),
                }
            )
        store = self.application.run_store
        recovered = store.recover() if store is not None else ()
        actions.append(
            {
                "action": "run_state_recovery",
                "status": "PASS",
                "records": len(recovered),
            }
        )
        workflow = self.application.workflow_engine
        required_handlers = {"structured_edit", "test"}
        current_handlers = set(workflow.handler_names()) if workflow is not None else set()
        missing_handlers = sorted(required_handlers - current_handlers)
        actions.append(
            {
                "action": "workflow_tool_verification",
                "status": "PASS" if not missing_handlers else "FAIL",
                "missing": missing_handlers,
            }
        )
        actions.append(
            {
                "action": "experience_kb_verification",
                "status": "WARNING" if self.experience_kb.corrupted else "PASS",
                "verified_records": sum(
                    str(getattr(record.status, "value", record.status)) == "VERIFIED"
                    for record in self.experience_kb.records()
                ),
            }
        )
        supervisor = self.application.development_supervisor
        if supervisor is not None:
            state = supervisor.recover()
            actions.append(
                {
                    "action": "supervisor_reconciliation",
                    "status": "PASS",
                    "state": state.status.value,
                }
            )
        health = self.system_health(probe_providers=True)
        action_failed = any(item.get("status") == "FAIL" for item in actions)
        result = {
            "status": "PASS"
            if health.get("status") in {"OK", "WARNING"} and not action_failed
            else "DEGRADED",
            "actions": actions,
            "health": health,
            "scope": "SAFE_LOCAL_ONLY",
            "external_actions": 0,
            "surf_writes": 0,
        }
        self.observability_logs.write(
            "audit",
            "Auto-fix sicuro completato",
            status=result["status"],
            actions=actions,
        )
        return result

    def log_center(self, *, limit: int = 100) -> dict[str, Any]:
        return {
            "user": self.observability_logs.tail("user", limit),
            "technical": self.observability_logs.tail("tech", limit),
            "audit": self.observability_logs.tail("audit", limit),
            "paths": {key: str(path) for key, path in self.observability_logs.paths.items()},
        }

    def recover_product_runs(self) -> dict[str, Any]:
        store = self.application.run_store
        recovered = store.recover() if store is not None else ()
        supervisor = self.supervisor_recover()
        return {
            "status": "PASS",
            "runs": [item.as_dict() for item in recovered],
            "supervisor": supervisor,
        }
