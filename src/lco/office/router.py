"""Office task classification and model/provider selection."""
from __future__ import annotations

from lco.providers import ModelRouter, ProductTaskType, RoutingMode

from .models import OfficeAgentManifest, OfficeMode, OfficeRouteDecision, OfficeTaskType


class OfficeTaskRouter:
    def __init__(self, model_router: ModelRouter | None = None, manifest: OfficeAgentManifest | None = None) -> None:
        self.model_router = model_router
        self.manifest = (manifest or OfficeAgentManifest()).validate()

    def classify(self, objective: str) -> OfficeTaskType:
        text = objective.casefold()
        if any(item in text for item in ("surf", "ifep", "inserisci", "invia", "operazioni da fare")):
            return OfficeTaskType.REAL_ACTION_PREPARATION
        if any(item in text for item in ("browser", "pagina", "web", "sito", "internet")):
            return OfficeTaskType.BROWSER_READONLY_CHECK
        if any(item in text for item in ("genera un documento", "documento word", "docx", "prepara un documento")):
            return OfficeTaskType.DOCUMENT_GENERATION
        if any(item in text for item in ("confronta documento", "confronta il pdf", "confronta il documento")):
            return OfficeTaskType.DOCUMENT_COMPARISON
        if any(item in text for item in ("riconcil", "timesheet", "calendario", "ore")):
            return OfficeTaskType.SPREADSHEET_RECONCILIATION
        if any(item in text for item in ("confronta", "mismatch", "differenze", "due excel", "due csv")):
            return OfficeTaskType.SPREADSHEET_RECONCILIATION
        if any(item in text for item in ("excel", "xlsx", "csv", "foglio", "spreadsheet", "dati")):
            return OfficeTaskType.SPREADSHEET_ANALYSIS
        if any(item in text for item in ("powershell", "script", "automazione locale", "elabora file")):
            return OfficeTaskType.LOCAL_FILE_AUTOMATION
        if any(item in text for item in ("report", "errori", "relazione")):
            return OfficeTaskType.REPORT_GENERATION
        return OfficeTaskType.MIXED_DOCUMENT_DATA

    def route(self, objective: str, *, mode: OfficeMode = OfficeMode.VERIFY, model: str = "AUTO") -> OfficeRouteDecision:
        task_type = self.classify(objective)
        workflow = {
            OfficeTaskType.SPREADSHEET_ANALYSIS: "office-spreadsheet-analysis",
            OfficeTaskType.SPREADSHEET_RECONCILIATION: "office-data-reconciliation",
            OfficeTaskType.DOCUMENT_GENERATION: "office-document-generation",
            OfficeTaskType.DOCUMENT_COMPARISON: "office-document-comparison",
            OfficeTaskType.REPORT_GENERATION: "office-report-builder",
            OfficeTaskType.BROWSER_READONLY_CHECK: "office-browser-readonly",
            OfficeTaskType.LOCAL_FILE_AUTOMATION: "office-local-automation",
            OfficeTaskType.REAL_ACTION_PREPARATION: "office-action-preparation",
            OfficeTaskType.MIXED_DOCUMENT_DATA: "office-custom-workflow",
        }[task_type]
        provider_id, selected_model = "AUTO", model
        if model == "AUTO" and self.model_router is not None:
            try:
                decision = self.model_router.route(ProductTaskType.BROWSER if task_type is OfficeTaskType.BROWSER_READONLY_CHECK else ProductTaskType.DOCUMENT, tools=True, mode=RoutingMode.AUTO)
                provider_id, selected_model = decision.provider_id, decision.model
            except (RuntimeError, ValueError):
                selected_model = self.manifest.preferred_model
        if selected_model == "AUTO":
            selected_model = self.manifest.preferred_model
        gate = "REAL_ACTION" if task_type is OfficeTaskType.REAL_ACTION_PREPARATION else "SAFE_AUTO"
        reason = f"Selezionato {workflow}: task_type={task_type.value}, modalità={mode.value}, tool governati=true"
        return OfficeRouteDecision(task_type, workflow, self.manifest.agent_id, provider_id, selected_model, mode, self.manifest.tools, gate, reason)


__all__ = ["OfficeTaskRouter"]
