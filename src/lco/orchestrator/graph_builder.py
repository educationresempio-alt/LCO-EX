"""Shallow construction of workflow graphs from explicit definitions."""

from time import perf_counter
from uuid import uuid4

from lco.core.graph_models import GraphEdge, GraphNode

from .graph_observer import GraphObserver
from .workflow_graph import WorkflowGraph


class GraphBuilder:
    def __init__(self, observer: GraphObserver | None = None) -> None:
        self.observer = observer or GraphObserver()

    def build(
        self,
        *,
        name: str,
        description: str,
        nodes: list[GraphNode],
        edges: list[GraphEdge],
        workflow_id: str | None = None,
        correlation_id: str | None = None,
    ) -> WorkflowGraph:
        started = perf_counter()
        graph = WorkflowGraph(
            workflow_id=workflow_id or str(uuid4()),
            name=name,
            correlation_id=correlation_id or str(uuid4()),
            nodes={item.node_id: item for item in nodes},
            edges={item.edge_id: item for item in edges},
            metadata={"description": description},
        )
        self.observer.record(
            workflow_id=graph.workflow_id,
            correlation_id=graph.correlation_id,
            event_type="GraphCreated",
            operation="build",
            succeeded=True,
            started=started,
        )
        return graph
