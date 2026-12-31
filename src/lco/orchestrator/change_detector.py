"""Structural and semantic change detection between workflow graphs."""

from lco.core.graph_models import GraphNode
from lco.core.replanning_models import NodeModification, WorkflowDiff

from .workflow_graph import WorkflowGraph


class ChangeDetector:
    def detect(self, current: WorkflowGraph, proposed: WorkflowGraph) -> WorkflowDiff:
        current_ids = set(current.nodes)
        proposed_ids = set(proposed.nodes)
        current_edges = set(current.edges)
        proposed_edges = set(proposed.edges)
        modified_edges = sorted(
            edge_id
            for edge_id in current_edges & proposed_edges
            if current.edges[edge_id] != proposed.edges[edge_id]
        )
        modified = [
            change
            for node_id in sorted(current_ids & proposed_ids)
            if (change := self._node_change(current.nodes[node_id], proposed.nodes[node_id]))
        ]
        return WorkflowDiff(
            added_tasks=sorted(proposed_ids - current_ids),
            removed_tasks=sorted(current_ids - proposed_ids),
            modified_tasks=modified,
            added_dependencies=sorted(proposed_edges - current_edges),
            removed_dependencies=sorted(current_edges - proposed_edges),
            modified_dependencies=modified_edges,
        )

    @staticmethod
    def _node_change(current: GraphNode, proposed: GraphNode) -> NodeModification | None:
        ignored = {"retry_count"}
        before = current.model_dump(exclude=ignored)
        after = proposed.model_dump(exclude=ignored)
        fields = sorted(key for key in before if before[key] != after[key])
        if not fields:
            return None
        return NodeModification(
            node_id=current.node_id,
            changed_fields=fields,
            previous_priority=current.priority,
            updated_priority=proposed.priority,
        )
