"""Serializable contracts for safe, governed REAL actions."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Mapping


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in sorted(value.items(), key=lambda item: str(item[0]))}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, StrEnum):
        return value.value
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(_json_value(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def _immutable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _immutable(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_immutable(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_immutable(item) for item in value)
    return value


class RealActionStatus(StrEnum):
    DRAFT = "DRAFT"
    PREVIEW_READY = "PREVIEW_READY"
    WAITING_USER = "WAITING_USER"
    APPROVED = "APPROVED"
    FROZEN = "FROZEN"
    PREFLIGHT = "PREFLIGHT"
    DRY_RUN = "DRY_RUN"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    SAFE_ABORT = "SAFE_ABORT"
    FAILED = "FAILED"
    ROLLED_BACK = "ROLLED_BACK"


class ApprovalStatus(StrEnum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True)
class ActionPlan:
    action_id: str
    run_id: str
    workflow_id: str
    agent_id: str
    action_type: str
    target: str
    scope: Mapping[str, Any]
    records_count: int
    files_involved: tuple[str, ...]
    input_hashes: Mapping[str, str]
    expected_changes: Mapping[str, Any]
    risk_level: str
    rollback_supported: bool
    dry_run_supported: bool
    approval_required: bool
    rollback_strategy: str = ""
    created_at: str = field(default_factory=now_iso)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "scope", _immutable(self.scope))
        object.__setattr__(self, "input_hashes", _immutable(self.input_hashes))
        object.__setattr__(self, "expected_changes", _immutable(self.expected_changes))
        object.__setattr__(self, "metadata", _immutable(self.metadata))
        object.__setattr__(self, "files_involved", tuple(self.files_involved))

    def canonical_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "run_id": self.run_id,
            "workflow_id": self.workflow_id,
            "agent_id": self.agent_id,
            "action_type": self.action_type,
            "target": self.target,
            "scope": self.scope,
            "records_count": self.records_count,
            "files_involved": list(self.files_involved),
            "input_hashes": self.input_hashes,
            "expected_changes": self.expected_changes,
            "risk_level": self.risk_level,
            "rollback_supported": self.rollback_supported,
            "dry_run_supported": self.dry_run_supported,
            "approval_required": self.approval_required,
            "rollback_strategy": self.rollback_strategy,
            "created_at": self.created_at,
            "metadata": self.metadata,
        }

    @property
    def plan_hash(self) -> str:
        return sha256_value(self.canonical_dict())

    def as_dict(self) -> dict[str, Any]:
        payload = self.canonical_dict()
        payload["plan_hash"] = self.plan_hash
        return payload


@dataclass(frozen=True)
class ApprovalBinding:
    action_id: str
    plan_hash: str
    scope_hash: str
    user_confirmation_event: str
    approved_at: str = field(default_factory=now_iso)
    expires_at: str = ""
    status: ApprovalStatus = ApprovalStatus.APPROVED

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "plan_hash": self.plan_hash,
            "scope_hash": self.scope_hash,
            "user_confirmation_event": self.user_confirmation_event,
            "approved_at": self.approved_at,
            "expires_at": self.expires_at,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class PreflightResult:
    status: str
    checks: Mapping[str, str]
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {"status": self.status, "checks": dict(self.checks), "warnings": list(self.warnings), "errors": list(self.errors)}


@dataclass(frozen=True)
class DryRunResult:
    status: str
    planned_changes: Mapping[str, Any]
    resolved_targets: tuple[str, ...]
    resolved_record_count: int
    warnings: tuple[str, ...] = ()
    mismatches: tuple[str, ...] = ()
    side_effects_expected: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "planned_changes": dict(self.planned_changes),
            "resolved_targets": list(self.resolved_targets),
            "resolved_record_count": self.resolved_record_count,
            "warnings": list(self.warnings),
            "mismatches": list(self.mismatches),
            "side_effects_expected": self.side_effects_expected,
        }


@dataclass(frozen=True)
class CheckpointRecord:
    checkpoint_id: str
    action_id: str
    created_at: str
    files: tuple[str, ...]
    input_hashes: Mapping[str, str]
    checkpoint_dir: str
    status: str = "CREATED"

    def as_dict(self) -> dict[str, Any]:
        return {"checkpoint_id": self.checkpoint_id, "action_id": self.action_id, "created_at": self.created_at, "files": list(self.files), "input_hashes": dict(self.input_hashes), "checkpoint_dir": self.checkpoint_dir, "status": self.status}


@dataclass(frozen=True)
class ActionEvent:
    event: str
    action_id: str
    run_id: str
    status: str
    timestamp: str = field(default_factory=now_iso)
    details: Mapping[str, Any] = field(default_factory=dict)
    plan_hash: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"event": self.event, "action_id": self.action_id, "run_id": self.run_id, "status": self.status, "timestamp": self.timestamp, "details": dict(self.details), "plan_hash": self.plan_hash}


@dataclass
class ActionRecord:
    plan: ActionPlan
    status: RealActionStatus = RealActionStatus.PREVIEW_READY
    approval_status: ApprovalStatus = ApprovalStatus.PENDING
    approval: ApprovalBinding | None = None
    checkpoint: CheckpointRecord | None = None
    preflight: PreflightResult | None = None
    dry_run: DryRunResult | None = None
    result: Mapping[str, Any] = field(default_factory=dict)
    error: str = ""
    final_status: str = ""
    created_at: str = field(default_factory=now_iso)
    approved_at: str = ""
    executed_at: str = ""
    completed_at: str = ""
    events: list[ActionEvent] = field(default_factory=list)

    @property
    def plan_hash(self) -> str:
        return self.plan.plan_hash

    def as_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.as_dict(),
            "status": self.status.value,
            "approval_status": self.approval_status.value,
            "approval": self.approval.as_dict() if self.approval else None,
            "checkpoint": self.checkpoint.as_dict() if self.checkpoint else None,
            "preflight": self.preflight.as_dict() if self.preflight else None,
            "dry_run": self.dry_run.as_dict() if self.dry_run else None,
            "result": dict(self.result),
            "error": self.error,
            "final_status": self.final_status,
            "created_at": self.created_at,
            "approved_at": self.approved_at,
            "executed_at": self.executed_at,
            "completed_at": self.completed_at,
            "events": [event.as_dict() for event in self.events],
        }


__all__ = ["ActionEvent", "ActionPlan", "ActionRecord", "ApprovalBinding", "ApprovalStatus", "CheckpointRecord", "DryRunResult", "PreflightResult", "RealActionStatus", "canonical_json", "now_iso", "sha256_value"]
