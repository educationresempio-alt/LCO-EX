# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical_path_validator imports and graph contract.
from lco.core.graph_models import WorkflowGraph

class GraphValidator:
    def validate(self, graph: WorkflowGraph) -> WorkflowGraph:
        ids=set(graph.nodes)
        if not ids:
            raise ValueError('graph must contain at least one node')
        seen=set()
        for edge in graph.edges.values():
            if edge.edge_id in seen:
                raise ValueError('duplicate edge')
            seen.add(edge.edge_id)
            if edge.source_node not in ids or edge.target_node not in ids:
                raise ValueError('invalid graph edge')
        if len([n for n in graph.nodes.values() if getattr(n, 'type', None) == 'START']) > 1:
            raise ValueError('multiple START nodes')
        return graph
