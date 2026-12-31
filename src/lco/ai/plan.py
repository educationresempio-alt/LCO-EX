"""Persistent, approval-gated multi-step action plans."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import uuid4

from .actions import ActionExecutor, ActionProposal, ActionRegistry, ActionState
from .policy import ActionPolicy, PersistentActionAuditStore, RiskLevel


class PlanState(str, Enum):
    DRAFT = "DRAFT"
    VALIDATED = "VALIDATED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


@dataclass
class ActionStep:
    step_id: str
    action: str
    parameters: dict[str, str]
    risk: RiskLevel = RiskLevel.LOW
    state: str = "PENDING"
    result: str = ""


@dataclass
class ActionPlan:
    plan_id: str
    steps: list[ActionStep]
    continue_on_error: bool = False
    state: PlanState = PlanState.DRAFT
    created_at: str = field(default_factory=lambda: __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat())


class PlanValidator:
    def __init__(self, registry: ActionRegistry, policy: ActionPolicy | None = None) -> None:
        self.registry = registry
        self.policy = policy or ActionPolicy()

    def validate(self, plan: ActionPlan) -> ActionPlan:
        if not plan.steps:
            raise ValueError("plan must contain at least one step")
        for step in plan.steps:
            decision = self.policy.decide(step.action)
            if not decision.allowed:
                raise ValueError(f"blocked action in plan: {step.action}")
            proposal = self.registry.propose(step.action, step.parameters, f"plan step {step.step_id}", decision.risk.value)
            if step.action in {"create_folder", "open_data_folder"}:
                self.registry.validate_path(proposal.parameters.get("path", ""))
            step.risk = decision.risk
        plan.state = PlanState.VALIDATED
        return plan


class PlanApproval:
    @staticmethod
    def approve(plan: ActionPlan) -> ActionPlan:
        if plan.state is not PlanState.VALIDATED:
            raise ValueError("only validated plans can be approved")
        plan.state = PlanState.APPROVED
        return plan

    @staticmethod
    def reject(plan: ActionPlan) -> ActionPlan:
        if plan.state not in {PlanState.DRAFT, PlanState.VALIDATED}:
            raise ValueError("plan cannot be rejected in its current state")
        plan.state = PlanState.REJECTED
        return plan


class PlanAudit:
    def __init__(self, store: PersistentActionAuditStore) -> None:
        self.store = store

    def record(self, plan: ActionPlan, detail: str) -> None:
        self.store.append(plan.plan_id, "action_plan", plan.state.value, detail)


class PlanExecutor:
    def __init__(self, action_executor: ActionExecutor, audit: PlanAudit) -> None:
        self.action_executor = action_executor
        self.audit = audit

    def run(self, plan: ActionPlan, *, confirmations: int = 1) -> ActionPlan:
        if plan.state is not PlanState.APPROVED:
            raise ValueError("explicit plan approval is required")
        plan.state = PlanState.RUNNING
        self.audit.record(plan, "plan started")
        failures = 0
        for step in plan.steps:
            if step.risk in {RiskLevel.MEDIUM, RiskLevel.HIGH} and confirmations < 2:
                step.state, step.result = "FAILED", "additional confirmation required"
                failures += 1
                if not plan.continue_on_error:
                    break
                continue
            proposal = ActionProposal(str(uuid4()), step.action, step.parameters, f"plan step {step.step_id}", step.risk.value)
            approved = self.action_executor.approve(proposal, confirmations=confirmations)
            completed, result = self.action_executor.execute(approved)
            step.state, step.result = completed.state.value, result
            if completed.state is not ActionState.EXECUTED:
                failures += 1
                if not plan.continue_on_error:
                    break
        plan.state = PlanState.FAILED if failures and not any(step.state == "EXECUTED" for step in plan.steps) else PlanState.PARTIAL if failures else PlanState.COMPLETED
        self.audit.record(plan, "plan completed")
        return plan


class ActionPlanStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def save(self, plan: ActionPlan) -> None:
        payload: dict[str, Any] = {"schema": "lco.action-plan.v1", "plan": asdict(plan)}
        payload["plan"]["state"] = plan.state.value
        for step in payload["plan"]["steps"]:
            step["risk"] = step["risk"].value if isinstance(step["risk"], RiskLevel) else step["risk"]
        fd, temp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def load(self) -> ActionPlan:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if payload.get("schema") != "lco.action-plan.v1":
            raise ValueError("unsupported action plan schema")
        raw = payload["plan"]
        steps = [ActionStep(s["step_id"], s["action"], s["parameters"], RiskLevel(s["risk"]), s.get("state", "PENDING"), s.get("result", "")) for s in raw["steps"]]
        return ActionPlan(raw["plan_id"], steps, raw.get("continue_on_error", False), PlanState(raw["state"]), raw["created_at"])
