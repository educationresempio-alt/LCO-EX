"""Typed contracts for the reusable LCO Office Agent.

The office vertical is deliberately independent from IFEP/SURF.  It starts in
PREPARE or VERIFY mode; REAL actions are represented as previews and remain
behind the existing workflow human gate.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class OfficeMode(StrEnum):
    PREPARE = "PREPARE"
    VERIFY = "VERIFY"
    REAL = "REAL"


class OfficeTaskType(StrEnum):
    SPREADSHEET_ANALYSIS = "spreadsheet_analysis"
    SPREADSHEET_RECONCILIATION = "spreadsheet_reconciliation"
    DOCUMENT_GENERATION = "document_generation"
    DOCUMENT_COMPARISON = "document_comparison"
    REPORT_GENERATION = "report_generation"
    BROWSER_READONLY_CHECK = "browser_readonly_check"
    LOCAL_FILE_AUTOMATION = "local_file_automation"
    MIXED_DOCUMENT_DATA = "mixed_document_data_workflow"
    REAL_ACTION_PREPARATION = "real_action_preparation"


@dataclass(frozen=True)
class OfficeAgentManifest:
    agent_id: str = "lco-office-agent"
    name: str = "LCO Office Agent"
    description: str = "Agente generale per attività documentali, dati e reportistica governata."
    category: str = "office_operations"
    version: str = "1.0.0"
    capabilities: tuple[str, ...] = (
        "document_read",
        "document_generate",
        "spreadsheet_read",
        "spreadsheet_compare",
        "spreadsheet_validate",
        "report_generate",
        "data_reconcile",
        "browser_readonly",
        "local_automation",
        "workflow_prepare",
        "real_action_prepare_only",
        "real_action_governed",
        "office_ifep_surf",
    )
    tools: tuple[str, ...] = (
        "filesystem_read",
        "filesystem_write_workspace",
        "spreadsheet_engine",
        "report_builder",
        "browser_cdp_readonly",
        "powershell_allowlist",
    )
    preferred_model: str = "qwen3-coder:30b"
    fallback_models: tuple[str, ...] = ("qwen3.6:35b-a3b", "gemma3:12b")
    workflow_templates: tuple[str, ...] = (
        "office-spreadsheet-analysis",
        "office-data-reconciliation",
        "office-document-generation",
        "office-document-comparison",
        "office-report-builder",
        "office-browser-readonly",
        "office-local-automation",
        "office-action-preparation",
        "office-custom-workflow",
    )
    human_gate_policy: str = "SAFE_AUTO for read/verify; REAL_ACTION always explicit"
    workspace_policy: str = "workspace confined; input paths read-only; outputs in workspace"
    enabled: bool = True
    mode_default: OfficeMode = OfficeMode.VERIFY

    def validate(self) -> "OfficeAgentManifest":
        if self.agent_id != "lco-office-agent" or not self.name.strip():
            raise ValueError("invalid LCO Office Agent identity")
        if self.category != "office_operations":
            raise ValueError("invalid Office Agent category")
        if not self.capabilities or "real_action_prepare_only" not in self.capabilities:
            raise ValueError("Office Agent must not expose automatic REAL writes")
        if self.mode_default is OfficeMode.REAL:
            raise ValueError("Office Agent cannot default to REAL mode")
        return self

    def as_dict(self) -> dict[str, Any]:
        self.validate()
        return {
            "agent_id": self.agent_id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "version": self.version,
            "capabilities": list(self.capabilities),
            "tools": list(self.tools),
            "preferred_model": self.preferred_model,
            "fallback_models": list(self.fallback_models),
            "fallback_model": self.fallback_models[0],
            "workflow_templates": list(self.workflow_templates),
            "human_gate_policy": self.human_gate_policy,
            "workspace_policy": self.workspace_policy,
            "enabled": self.enabled,
            "mode_default": self.mode_default.value,
            "runtime_type": "assistant",
            "real_mode": False,
            "test_mode": True,
        }


@dataclass(frozen=True)
class OfficeRouteDecision:
    task_type: OfficeTaskType
    workflow_id: str
    agent_id: str
    provider_id: str
    model: str
    mode: OfficeMode
    tools: tuple[str, ...]
    human_gate: str
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "task_type": self.task_type.value,
            "workflow_id": self.workflow_id,
            "agent_id": self.agent_id,
            "provider": self.provider_id,
            "model": self.model,
            "mode": self.mode.value,
            "tools": list(self.tools),
            "human_gate": self.human_gate,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ActionPreview:
    action_id: str
    operation: str
    target: str
    mode: OfficeMode
    files: tuple[str, ...] = ()
    records: int = 0
    changes: tuple[str, ...] = ()
    risk: str = "LOW"
    rollback_available: bool = True
    authorization: str = "CONFIRM_REQUIRED"
    status: str = "WAITING_USER"
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "action_id": self.action_id,
            "operation": self.operation,
            "target": self.target,
            "mode": self.mode.value,
            "files": list(self.files),
            "records": self.records,
            "changes": list(self.changes),
            "risk": self.risk,
            "rollback_available": self.rollback_available,
            "authorization": self.authorization,
            "status": self.status,
            "metadata": self.metadata,
        }


__all__ = ["ActionPreview", "OfficeAgentManifest", "OfficeMode", "OfficeRouteDecision", "OfficeTaskType"]
