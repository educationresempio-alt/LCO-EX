# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical_path_analyzer imports and critical-path contract.
from lco.core.graph_models import CriticalPath
from .topological_sorter import TopologicalSorter
class PathCalculator:
    def __init__(self, sorter=None): self.sorter=sorter
    def calculate(self, graph):
        order=(self.sorter or TopologicalSorter()).sort(graph)
        if not order:
            return CriticalPath(nodes=[])
        parents={node:[] for node in graph.nodes}
        for edge in graph.edge_list:
            parents[edge.target_node].append(edge.source_node)
        best={}; paths={}
        for node in order:
            duration=float(graph.nodes[node].estimated_duration)
            candidates=[(best[p], paths[p]) for p in sorted(parents[node]) if p in best]
            score, path=max(candidates, key=lambda item: (item[0], tuple(item[1]))) if candidates else (0.0, [])
            best[node]=score+duration; paths[node]=path+[node]
        return CriticalPath(nodes=max((paths[n] for n in order), key=lambda p: (best[p[-1]], tuple(p))))
