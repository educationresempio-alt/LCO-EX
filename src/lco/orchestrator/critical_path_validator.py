"""Consistency validation for critical paths, timings and aggregate statistics."""

from lco.core.critical_path_models import CriticalPathReport
from lco.core.exceptions import InconsistentGraphStateError

from .graph_validator import GraphValidator
from .workflow_graph import WorkflowGraph


class CriticalPathValidator:
    def __init__(self) -> None:
        self.graphs = GraphValidator()

    def validate(self, graph: WorkflowGraph, report: CriticalPathReport) -> None:
        self.graphs.validate(graph)
        edge_pairs = {(edge.source_node, edge.target_node) for edge in graph.edge_list}
        path = report.critical_path.nodes
        if any(
            (left, right) not in edge_pairs for left, right in zip(path, path[1:], strict=False)
        ):
            raise InconsistentGraphStateError("Critical path is not continuous")
        path_duration = sum(graph.nodes[node_id].estimated_duration for node_id in path)
        if abs(path_duration - report.duration.minimum_duration) > 1e-9:
            raise InconsistentGraphStateError("Critical path duration is inconsistent")
        critical_count = sum(item.critical for item in report.timings.values())
        if critical_count != report.statistics.critical_nodes:
            raise InconsistentGraphStateError("Critical node statistics are inconsistent")
