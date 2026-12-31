"""Deterministic user-task intake over workflow templates and model routing."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from lco.providers import ModelRouter, ProductTaskType, RoutingMode

from .engine import WorkflowEngine, WorkflowPreview
from lco.office import OfficeMode, OfficeTaskRouter


@dataclass(frozen=True)
class TaskIntakeRequest:
    objective: str
    workspace: Path | None = None
    agent_id: str = "AUTO"
    model: str = "AUTO"
    authorization_level: str = "SAFE_AUTO"
    notes: str = ""
    mode: str = "VERIFY"


@dataclass(frozen=True)
class TaskIntakePlan:
    workflow_id: str
    agent_id: str
    provider_id: str
    model: str
    summary: str
    tools: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    human_gates: tuple[str, ...] = ()
    step_names: tuple[str, ...] = ()
    inputs: dict[str, object] = field(default_factory=dict)
    mode: str = "VERIFY"

    def as_dict(self) -> dict[str, object]:
        return {"workflow_id": self.workflow_id, "agent_id": self.agent_id, "provider": self.provider_id, "model": self.model, "summary": self.summary, "tools": list(self.tools), "artifacts": list(self.artifacts), "human_gates": list(self.human_gates), "step_names": list(self.step_names), "inputs": self.inputs, "mode": self.mode}


class UserTaskIntake:
    def __init__(self, engine: WorkflowEngine, router: ModelRouter | None = None, office_router: OfficeTaskRouter | None = None) -> None:
        self.engine = engine
        self.router = router
        self.office_router = office_router

    def choose_workflow(self, objective: str) -> str:
        text = objective.casefold()
        office_terms = ("excel", "xlsx", "timesheet", "calendario", "riconcil", "documento word", "docx", "office agent", "totali tornano", "prepara un documento", "controlla questi dati", "report degli errori")
        if self.office_router is not None and any(word in text for word in office_terms):
            return self.office_router.route(objective).workflow_id
        if any(word in text for word in ("confronta", "dataset", "csv", "xlsx", "dati")):
            return "compare-datasets"
        if any(word in text for word in ("browser", "pagina", "web", "sito", "ricerca online")):
            return "browser-readonly"
        if any(word in text for word in ("powershell", "script", "automazione", "comando locale")):
            return "local-automation"
        if any(word in text for word in ("codice", "progetto", "bug", "test", "funzione")):
            return "code-edit-test"
        return "document-data-report"

    def plan(self, request: TaskIntakeRequest) -> TaskIntakePlan:
        objective = request.objective.strip()
        if not objective:
            raise ValueError("objective is required")
        explicit_office = request.agent_id.casefold().replace("_", "-") in {"lco-office-agent", "lco office agent"}
        office_decision = self.office_router.route(objective, mode=OfficeMode(request.mode), model=request.model) if explicit_office and self.office_router is not None else None
        workflow_id = office_decision.workflow_id if office_decision is not None else self.choose_workflow(objective)
        preview: WorkflowPreview = self.engine.preview(workflow_id)
        provider, model = "AUTO", "AUTO"
        if self.office_router is not None and workflow_id.startswith("office-"):
            decision = self.office_router.route(objective, mode=OfficeMode(request.mode), model=request.model)
            provider, model = decision.provider_id, decision.model
        try:
            task_type = ProductTaskType.CODING if workflow_id == "code-edit-test" else ProductTaskType.BROWSER if workflow_id == "browser-readonly" else ProductTaskType.DOCUMENT
            routing_decision = self.router.route(task_type, tools=True, mode=RoutingMode.AUTO) if self.router is not None else None
            if routing_decision is not None:
                provider, model = routing_decision.provider_id, routing_decision.model
        except (RuntimeError, ValueError):
            pass
        if request.model != "AUTO":
            model = request.model
        selected_agent = preview.agent_id if request.agent_id == "AUTO" else ("lco-office-agent" if explicit_office else request.agent_id)
        return TaskIntakePlan(workflow_id, selected_agent, provider, model, objective, preview.tools, preview.artifacts, preview.human_gates, preview.step_names, {"objective": objective, "workspace": str(request.workspace) if request.workspace else "", "notes": request.notes}, request.mode)


__all__ = ["TaskIntakePlan", "TaskIntakeRequest", "UserTaskIntake"]
