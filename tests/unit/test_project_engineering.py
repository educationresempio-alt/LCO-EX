from lco.project import (
    Backlog, BacklogItem, BacklogStatus, ContinuousEngineering, DependencyGraph,
    DependencyGraphError, EngineeringPlanner, RiskEngine, RiskLevel,
)


def item(item_id: str, **kwargs):
    return BacklogItem(item_id, kwargs.pop("problem", item_id), **kwargs)


def test_backlog_priority_and_cycle_safe_selection():
    backlog = Backlog()
    backlog.add(item("base", product_value=50, technical_value=60, risk=10, priority=60, impact=50))
    backlog.add(item("next", product_value=90, technical_value=80, risk=10, priority=90, impact=90, dependencies=("base",)))
    result = EngineeringPlanner().select(backlog)
    assert result.selected_id == "next"
    assert result.risk is RiskLevel.LOW


def test_dependency_graph_rejects_cycle_without_corrupting_graph():
    graph = DependencyGraph()
    graph.add("a")
    graph.add("b", ("a",))
    try:
        graph.add("a", ("b",))
    except DependencyGraphError:
        pass
    assert graph.topological_order() == ("a", "b")


def test_blocked_and_human_required_are_not_selected():
    backlog = Backlog()
    backlog.add(item("blocked", product_value=100, technical_value=100, risk=90, priority=100, impact=100, status=BacklogStatus.BLOCKED))
    backlog.add(item("human", product_value=90, technical_value=90, risk=20, priority=90, impact=90, status=BacklogStatus.HUMAN_REQUIRED))
    assert EngineeringPlanner().select(backlog).selected_id is None


def test_missing_dependency_is_blocked_without_planner_key_error():
    backlog = Backlog(
        [
            item(
                "orphan",
                product_value=100,
                technical_value=100,
                risk=10,
                priority=100,
                impact=100,
                dependencies=("missing",),
            )
        ]
    )
    result = EngineeringPlanner().select(backlog)
    assert result.selected_id is None


def test_continuous_engineering_only_plans():
    backlog = Backlog([item("p", product_value=80, technical_value=70, risk=20, priority=80, impact=75)])
    cycle = ContinuousEngineering().plan_cycle(backlog, "C-1")
    assert cycle.planning.selected_id == "p"
    assert "inspect evidence" in cycle.command


def test_planner_queue_executes_one_governed_task_and_handles_failure():
    backlog = Backlog([item("p", product_value=80, technical_value=70, risk=20, priority=80, impact=75)])
    engine = ContinuousEngineering()
    plan = engine.queue_next(backlog)
    assert plan.selected_id == "p"
    assert engine.queue_size() == 1
    outcome = engine.execute_next(lambda selected: f"verified:{selected.item_id}")
    assert outcome is not None and outcome.status == "COMPLETED"
    assert outcome.result == "verified:p"
    assert engine.execute_next(lambda selected: "unreachable") is None

    engine.queue_next(backlog)
    failed = engine.execute_next(lambda selected: (_ for _ in ()).throw(RuntimeError("test failure")))
    assert failed is not None and failed.status == "FAILED"


def test_risk_classification_is_deterministic():
    value = item("r", product_value=1, technical_value=1, risk=71, priority=1, impact=1)
    assert RiskEngine().classify(value) is RiskLevel.HIGH
