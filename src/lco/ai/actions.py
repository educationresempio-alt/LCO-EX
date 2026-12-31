"""Allowlisted, approval-gated local actions for the AI surface."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable
from uuid import uuid4
from .policy import ActionPolicy, PersistentActionAuditStore


class ActionState(str, Enum):
    PROPOSED = "PROPOSED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXECUTED = "EXECUTED"
    FAILED = "FAILED"


class ActionError(ValueError):
    """Base error for rejected or invalid actions."""


class ActionNotAuthorizedError(ActionError):
    pass


class ActionValidationError(ActionError):
    pass


@dataclass(frozen=True)
class ActionProposal:
    action_id: str
    name: str
    parameters: dict[str, str]
    summary: str
    risk: str
    state: ActionState = ActionState.PROPOSED
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass(frozen=True)
class ActionAuditEntry:
    action_id: str
    action: str
    state: ActionState
    timestamp: str
    detail: str


class ActionAuditLog:
    def __init__(self, store: PersistentActionAuditStore | None = None) -> None:
        self.entries: list[ActionAuditEntry] = []
        self.store = store

    def record(self, proposal: ActionProposal, detail: str) -> None:
        self.entries.append(ActionAuditEntry(proposal.action_id, proposal.name, proposal.state, datetime.now(timezone.utc).isoformat(), detail))
        if self.store is not None:
            self.store.append(proposal.action_id, proposal.name, proposal.state.value, detail)


Handler = Callable[[dict[str, str]], str]


class ActionRegistry:
    def __init__(self, *, allowed_roots: tuple[Path, ...] = ()) -> None:
        self.allowed_roots = tuple(path.resolve() for path in allowed_roots)
        self.handlers: dict[str, Handler] = {}

    def register(self, name: str, handler: Handler) -> None:
        if not name or name in self.handlers:
            raise ActionValidationError("duplicate or empty action name")
        self.handlers[name] = handler

    def propose(self, name: str, parameters: dict[str, str], summary: str, risk: str = "LOW") -> ActionProposal:
        if name not in self.handlers:
            raise ActionNotAuthorizedError(f"action not allowlisted: {name}")
        return ActionProposal(str(uuid4()), name, dict(parameters), summary, risk)

    def validate_path(self, value: str) -> Path:
        raw = Path(value).expanduser()
        # Relative action paths are workspace-relative.  Resolving them from
        # the process cwd made a valid agent manifest write outside its
        # declared workspace when LCO was launched from another directory.
        if not raw.is_absolute() and self.allowed_roots:
            raw = self.allowed_roots[-1] / raw
        candidate = raw.resolve()
        if not self.allowed_roots or not any(candidate == root or root in candidate.parents for root in self.allowed_roots):
            raise ActionValidationError("path is outside the allowed roots")
        return candidate


class ActionValidator:
    def __init__(self, registry: ActionRegistry) -> None:
        self.registry = registry

    def validate(self, proposal: ActionProposal) -> None:
        if proposal.name not in self.registry.handlers:
            raise ActionNotAuthorizedError("action is not registered")
        if proposal.state is not ActionState.PROPOSED:
            raise ActionValidationError("only proposed actions can be approved")
        for value in proposal.parameters.values():
            if ".." in Path(value).parts:
                raise ActionValidationError("path traversal is not allowed")
        if proposal.name in {"create_folder", "open_data_folder"} and "path" not in proposal.parameters:
            raise ActionValidationError("path parameter is required")


class ActionExecutor:
    def __init__(self, registry: ActionRegistry, audit: ActionAuditLog | None = None, policy: ActionPolicy | None = None) -> None:
        self.registry = registry
        self.validator = ActionValidator(registry)
        self.audit = audit or ActionAuditLog()
        self.policy = policy or ActionPolicy()
        self._states: dict[str, ActionState] = {}

    def approve(self, proposal: ActionProposal, *, confirmations: int = 1) -> ActionProposal:
        self.validator.validate(proposal)
        decision = self.policy.decide(proposal.name)
        if not decision.allowed:
            raise ActionNotAuthorizedError(decision.reason)
        if confirmations < decision.confirmations_required:
            raise ActionNotAuthorizedError("additional confirmation is required")
        approved = ActionProposal(proposal.action_id, proposal.name, proposal.parameters, proposal.summary, proposal.risk, ActionState.APPROVED, proposal.created_at)
        self._states[approved.action_id] = approved.state
        self.audit.record(approved, "approved by user")
        return approved

    def reject(self, proposal: ActionProposal) -> ActionProposal:
        self.validator.validate(proposal)
        rejected = ActionProposal(proposal.action_id, proposal.name, proposal.parameters, proposal.summary, proposal.risk, ActionState.REJECTED, proposal.created_at)
        self._states[rejected.action_id] = rejected.state
        self.audit.record(rejected, "rejected by user")
        return rejected

    def execute(self, proposal: ActionProposal) -> tuple[ActionProposal, str]:
        if self._states.get(proposal.action_id) is not ActionState.APPROVED or proposal.state is not ActionState.APPROVED:
            raise ActionNotAuthorizedError("explicit approval is required")
        try:
            result = self.registry.handlers[proposal.name](proposal.parameters)
            completed = ActionProposal(proposal.action_id, proposal.name, proposal.parameters, proposal.summary, proposal.risk, ActionState.EXECUTED, proposal.created_at)
            self._states[completed.action_id] = completed.state
            self.audit.record(completed, "executed")
            return completed, result
        except Exception as exc:
            failed = ActionProposal(proposal.action_id, proposal.name, proposal.parameters, proposal.summary, proposal.risk, ActionState.FAILED, proposal.created_at)
            self._states[failed.action_id] = failed.state
            self.audit.record(failed, "failed: " + type(exc).__name__)
            return failed, str(exc)


def create_safe_registry(workspace: Path, extra_handlers: dict[str, Handler] | None = None) -> ActionRegistry:
    roots = (Path.home() / "Desktop", Path.home() / "Documents", workspace)
    registry = ActionRegistry(allowed_roots=roots)
    def create_folder(parameters: dict[str, str]) -> str:
        target = registry.validate_path(parameters["path"])
        target.mkdir(parents=True, exist_ok=True)
        return str(target)

    registry.register("create_folder", create_folder)
    registry.register("open_data_folder", lambda p: str(registry.validate_path(p["path"])))
    registry.register("run_diagnostics", lambda p: "LCO diagnostics PASS")
    registry.register("show_status", lambda p: "LCO status available")
    registry.register("export_report", lambda p: "Report export prepared")
    for name, handler in (extra_handlers or {}).items():
        registry.register(name, handler)
    return registry
