"""Critical Path Method earliest/latest and total/free slack calculation."""

from lco.core.critical_path_models import NodeTiming

from .topological_sorter import TopologicalSorter
from .workflow_graph import WorkflowGraph


class SlackCalculator:
    def __init__(self, sorter: TopologicalSorter | None = None) -> None:
        self.sorter = sorter or TopologicalSorter()

    def calculate(self, graph: WorkflowGraph) -> dict[str, NodeTiming]:
        order = self.sorter.sort(graph)
        incoming, outgoing = self._adjacency(graph)
        earliest_start: dict[str, float] = {}
        earliest_finish: dict[str, float] = {}
        for node_id in order:
            earliest_start[node_id] = max(
                (earliest_finish[parent] for parent in incoming[node_id]), default=0
            )
            earliest_finish[node_id] = (
                earliest_start[node_id] + graph.nodes[node_id].estimated_duration
            )
        workflow_duration = max(earliest_finish.values(), default=0)
        latest_start: dict[str, float] = {}
        latest_finish: dict[str, float] = {}
        for node_id in reversed(order):
            latest_finish[node_id] = min(
                (latest_start[child] for child in outgoing[node_id]), default=workflow_duration
            )
            latest_start[node_id] = latest_finish[node_id] - graph.nodes[node_id].estimated_duration
        return self._timings(
            graph, order, outgoing, earliest_start, earliest_finish, latest_start, latest_finish
        )

    @staticmethod
    def _adjacency(graph: WorkflowGraph) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
        incoming: dict[str, list[str]] = {node_id: [] for node_id in graph.nodes}
        outgoing: dict[str, list[str]] = {node_id: [] for node_id in graph.nodes}
        for edge in graph.edge_list:
            incoming[edge.target_node].append(edge.source_node)
            outgoing[edge.source_node].append(edge.target_node)
        return incoming, outgoing

    @staticmethod
    def _timings(
        graph: WorkflowGraph,
        order: list[str],
        outgoing: dict[str, list[str]],
        es: dict[str, float],
        ef: dict[str, float],
        ls: dict[str, float],
        lf: dict[str, float],
    ) -> dict[str, NodeTiming]:
        timings: dict[str, NodeTiming] = {}
        for node_id in order:
            total = max(0.0, ls[node_id] - es[node_id])
            free = max(
                0.0,
                min((es[child] for child in outgoing[node_id]), default=lf[node_id]) - ef[node_id],
            )
            timings[node_id] = NodeTiming(
                node_id=node_id,
                estimated_duration=graph.nodes[node_id].estimated_duration,
                earliest_start=es[node_id],
                earliest_finish=ef[node_id],
                latest_start=ls[node_id],
                latest_finish=lf[node_id],
                total_slack=total,
                free_slack=free,
                critical=total <= 1e-9,
            )
        return timings
