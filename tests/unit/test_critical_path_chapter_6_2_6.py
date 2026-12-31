"""Shared Critical Path fixture used by the historical integration contract."""
from __future__ import annotations

from lco.core.graph_models import GraphEdge, GraphNode, GraphNodeType
from lco.core.workflow_models import WorkflowTaskStatus
from lco.orchestrator.workflow_graph import WorkflowGraph


def _node(node_id: str, duration: float, kind: GraphNodeType) -> GraphNode:
    return GraphNode(
        workflow_id="workflow",
        node_id=node_id,
        correlation_id="critical-path-fixture",
        task_id=f"task-{node_id}",
        name=node_id,
        type=kind,
        status=WorkflowTaskStatus.PENDING,
        estimated_duration=duration,
    )


def graph() -> WorkflowGraph:
    """A deterministic 1 + 3 + 1 workflow with minimum duration five."""
    return WorkflowGraph(
        workflow_id="workflow",
        name="Critical Path Integration",
        correlation_id="critical-path-fixture",
        nodes=[
            _node("start", 1, GraphNodeType.START),
            _node("work", 3, GraphNodeType.IMPLEMENTATION),
            _node("end", 1, GraphNodeType.END),
        ],
        edges=[
            GraphEdge(edge_id="start-work", source_node="start", target_node="work"),
            GraphEdge(edge_id="work-end", source_node="work", target_node="end"),
        ],
    )


def test_critical_path_fixture_has_expected_duration() -> None:
    assert sum(node.estimated_duration for node in graph().nodes.values()) == 5
