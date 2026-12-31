from pathlib import Path

import pytest

from lco.ai.actions import ActionAuditLog, ActionExecutor, create_safe_registry
from lco.ai.plan import ActionPlan, ActionPlanStore, ActionStep, PlanApproval, PlanAudit, PlanExecutor, PlanState, PlanValidator
from lco.ai.policy import PersistentActionAuditStore, RiskLevel


def setup(tmp_path: Path):
    registry = create_safe_registry(tmp_path)
    audit_store = PersistentActionAuditStore(tmp_path / "audit.json")
    executor = ActionExecutor(registry, ActionAuditLog(audit_store))
    return registry, audit_store, executor


def test_valid_plan_approval_run_and_persistence(tmp_path: Path) -> None:
    registry, store, executor = setup(tmp_path)
    plan = ActionPlan("p1", [ActionStep("s1", "show_status", {})])
    PlanValidator(registry).validate(plan)
    PlanApproval.approve(plan)
    PlanExecutor(executor, PlanAudit(store)).run(plan)
    assert plan.state is PlanState.COMPLETED
    path = tmp_path / "plan.json"
    ActionPlanStore(path).save(plan)
    assert ActionPlanStore(path).load().state is PlanState.COMPLETED


def test_blocked_step_and_rejection(tmp_path: Path) -> None:
    registry, _, _ = setup(tmp_path)
    plan = ActionPlan("p2", [ActionStep("s1", "delete_everything", {})])
    with pytest.raises(ValueError):
        PlanValidator(registry).validate(plan)
    safe = ActionPlan("p3", [ActionStep("s1", "show_status", {})])
    PlanValidator(registry).validate(safe)
    PlanApproval.reject(safe)
    assert safe.state is PlanState.REJECTED


def test_medium_step_requires_additional_confirmation(tmp_path: Path) -> None:
    registry, store, executor = setup(tmp_path)
    plan = ActionPlan("p4", [ActionStep("s1", "create_folder", {"path": str(tmp_path / "x")}, RiskLevel.MEDIUM)])
    PlanValidator(registry).validate(plan)
    PlanApproval.approve(plan)
    PlanExecutor(executor, PlanAudit(store)).run(plan, confirmations=1)
    assert plan.state is PlanState.FAILED
