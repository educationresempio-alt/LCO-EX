"""Dynamic replanning behavior, state preservation and observability."""

import pytest

from lco.core.event_bus import EventBus
from lco.core.exceptions import GraphValidationError
from lco.core.graph_models import GraphEdge, GraphNode, GraphNodeType, GraphPriority
from lco.core.replanning_models import ReplanningPolicy, ReplanningTrigger
from lco.core.workflow_models import WorkflowTaskStatus
from lco.orchestrator.change_detector import ChangeDetector
from lco.orchestrator.dynamic_replanner import DynamicReplanner
from lco.orchestrator.graph_observer import GraphObserver
from lco.orchestrator.workflow_graph import WorkflowGraph


def node(node_id, kind, *, priority=GraphPriority.NORMAL, status=WorkflowTaskStatus.PENDING):
    return GraphNode(
        workflow_id="workflow",
        node_id=node_id,
        correlation_id="correlation",
        task_id=f"task-{node_id}",
        name=node_id,
        type=kind,
        priority=priority,
        status=status,
        estimated_duration=1,
    )


def graph(*, middle_priority=GraphPriority.NORMAL, middle_status=WorkflowTaskStatus.PENDING):
    return WorkflowGraph(
        workflow_id="workflow",
        name="Replanning",
        correlation_id="correlation",
        nodes=[
            node("start", GraphNodeType.START, status=WorkflowTaskStatus.COMPLETED),
            node(
                "middle",
                GraphNodeType.IMPLEMENTATION,
                priority=middle_priority,
                status=middle_status,
            ),
            node("end", GraphNodeType.END),
        ],
        edges=[
            GraphEdge(edge_id="e1", source_node="start", target_node="middle"),
            GraphEdge(edge_id="e2", source_node="middle", target_node="end"),
        ],
        metadata={"events": ["existing"], "metrics": {"retries": 1}, "checkpoints": ["cp-1"]},
    )


def replan(
    current, proposed, trigger=ReplanningTrigger.PRIORITY_CHANGED, policy=ReplanningPolicy.ALWAYS
):
    return DynamicReplanner().replan(
        current, proposed, trigger=trigger, policy=policy, reason="test change"
    )


def test_no_change_does_not_replan_even_with_always_policy():
    current = graph()
    report = replan(current, graph())
    assert not report.replanned and not report.diff.has_changes


def test_priority_change_is_detected_and_applied():
    current = graph()
    report = replan(current, graph(middle_priority=GraphPriority.HIGH))
    assert report.replanned
    assert current.nodes["middle"].priority is GraphPriority.HIGH
    assert report.diff.modified_tasks[0].changed_fields == ["priority"]


def test_failure_policy_replans_failed_task():
    current = graph()
    proposed = graph(middle_status=WorkflowTaskStatus.FAILED)
    report = replan(current, proposed, ReplanningTrigger.TASK_FAILED, ReplanningPolicy.ON_FAILURE)
    assert report.replanned
    assert current.nodes["middle"].status is WorkflowTaskStatus.FAILED


def test_added_task_and_dependencies_are_applied():
    current = graph()
    proposed = graph()
    proposed.nodes["validation"] = node("validation", GraphNodeType.VALIDATION)
    proposed.node_list.append(proposed.nodes["validation"])
    proposed.edges.pop("e2")
    proposed.edge_list = [proposed.edges["e1"]]
    for edge in (
        GraphEdge(edge_id="e3", source_node="middle", target_node="validation"),
        GraphEdge(edge_id="e4", source_node="validation", target_node="end"),
    ):
        proposed.edges[edge.edge_id] = edge
        proposed.edge_list.append(edge)
    report = replan(current, proposed)
    assert report.diff.added_tasks == ["validation"]
    assert "validation" in current.nodes
    assert report.updated_plan.topological_order == ["start", "middle", "validation", "end"]


def test_removed_unfinished_task_is_applied_when_graph_remains_valid():
    current = graph()
    proposed = WorkflowGraph(
        workflow_id="workflow",
        name="Replanning",
        correlation_id="correlation",
        nodes=[
            node("start", GraphNodeType.START, status=WorkflowTaskStatus.COMPLETED),
            node("end", GraphNodeType.END),
        ],
        edges=[GraphEdge(edge_id="direct", source_node="start", target_node="end")],
    )
    report = replan(current, proposed)
    assert report.diff.removed_tasks == ["middle"]
    assert "middle" not in current.nodes


def test_completed_task_state_and_observability_metadata_are_preserved():
    current = graph()
    proposed = graph()
    proposed.nodes["start"].name = "changed"
    proposed.metadata = {"new_context": True}
    report = replan(current, proposed)
    assert current.nodes["start"].name == "start"
    assert report.preserved_completed_tasks == ["start"]
    assert current.metadata["events"] == ["existing"]
    assert current.metadata["metrics"] == {"retries": 1}
    assert current.metadata["checkpoints"] == ["cp-1"]


def test_report_is_serializable_and_describes_impact():
    report = replan(graph(), graph(middle_priority=GraphPriority.CRITICAL))
    restored = type(report).model_validate_json(report.model_dump_json())
    assert restored == report
    assert report.reason == "test change"
    assert report.affected_tasks == ["middle"]


def test_diff_reports_added_removed_and_modified_items():
    current = graph()
    proposed = graph(middle_priority=GraphPriority.HIGH)
    proposed.nodes["extra"] = node("extra", GraphNodeType.REPORT)
    proposed.nodes.pop("middle")
    diff = ChangeDetector().detect(current, proposed)
    assert diff.added_tasks == ["extra"]
    assert diff.removed_tasks == ["middle"]


def test_replanning_events_are_emitted_in_order():
    bus = EventBus()
    events = []
    bus.subscribe(None, events.append)
    replanner = DynamicReplanner(observer=GraphObserver(bus))
    replanner.replan(
        graph(),
        graph(middle_priority=GraphPriority.HIGH),
        trigger=ReplanningTrigger.PRIORITY_CHANGED,
        policy=ReplanningPolicy.ON_PRIORITY_CHANGE,
        reason="priority",
    )
    types = [event.event_type for event in events]
    assert types == [
        "ReplanningRequested",
        "WorkflowDiffGenerated",
        "ReplanningStarted",
        "WorkflowUpdated",
        "PlanUpdated",
        "ReplanningCompleted",
    ]


def test_never_policy_preserves_original_graph():
    current = graph()
    report = replan(
        current, graph(middle_priority=GraphPriority.CRITICAL), policy=ReplanningPolicy.NEVER
    )
    assert not report.replanned
    assert current.nodes["middle"].priority is GraphPriority.NORMAL


def test_priority_policy_ignores_unrelated_trigger():
    current = graph()
    report = replan(
        current,
        graph(middle_priority=GraphPriority.HIGH),
        ReplanningTrigger.POLICY_CHANGED,
        ReplanningPolicy.ON_PRIORITY_CHANGE,
    )
    assert not report.replanned


def test_invalid_replanning_rolls_back_without_regression():
    current = graph()
    proposed = graph()
    proposed.edges["cycle"] = GraphEdge(edge_id="cycle", source_node="end", target_node="start")
    proposed.edge_list.append(proposed.edges["cycle"])
    before = current.definition()
    with pytest.raises(GraphValidationError):
        replan(current, proposed)
    assert current.definition() == before
