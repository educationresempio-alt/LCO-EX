# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dynamic_replanner.py.
from lco.core.graph_models import WorkflowGraph as _WorkflowGraph
from lco.core.exceptions import GraphValidationError
class WorkflowGraph(_WorkflowGraph):
    def validate(self):
        ids=set(self.nodes)
        if any(e.source_node not in ids or e.target_node not in ids for e in self.edges.values()):
            raise GraphValidationError('invalid graph')
        adj={n:[] for n in ids}
        for edge in self.edges.values(): adj[edge.source_node].append(edge.target_node)
        visiting=set(); visited=set()
        def visit(node):
            if node in visiting: raise GraphValidationError('cycle detected')
            if node in visited: return
            visiting.add(node)
            for target in adj[node]: visit(target)
            visiting.remove(node); visited.add(node)
        for node in ids: visit(node)
        return self
