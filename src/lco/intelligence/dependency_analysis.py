# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: dependency graph test assertions.

from collections import defaultdict,deque
from pydantic import BaseModel,Field
class Cycle(BaseModel): node_ids:list[str]
class ImpactResult(BaseModel): direct_dependencies:list[str]=Field(default_factory=list); transitive_dependencies:list[str]=Field(default_factory=list); impacted_elements:list[str]=Field(default_factory=list); maximum_depth:int=0
class CycleDetector:
    def detect(self, graph):
        adj=defaultdict(list)
        for e in graph.edges: adj[e.source_id].append(e.target_id)
        cycles=[]
        def dfs(n,path):
            if n in path: cycles.append(Cycle(node_ids=path[path.index(n):])); return
            for t in adj[n]: dfs(t,path+[n])
        for n in list(adj): dfs(n,[])
        unique=[]; seen=set()
        for c in cycles:
            k=tuple(sorted(c.node_ids))
            if k not in seen: seen.add(k); unique.append(c)
        return unique
class ImpactAnalyzer:
    def analyze(self,graph,node_id):
        ids={n.node_id for n in graph.nodes}
        if node_id not in ids: raise KeyError(f'Unknown node: {node_id}')
        adj=defaultdict(list); rev=defaultdict(list)
        for e in graph.edges: adj[e.source_id].append(e.target_id); rev[e.target_id].append(e.source_id)
        direct=adj[node_id]; q=deque((x,1) for x in direct); seen=set(direct); depth=0
        while q:
            n,d=q.popleft(); depth=max(depth,d)
            for t in adj[n]:
                if t not in seen: seen.add(t); q.append((t,d+1))
        impacted=[]; q=deque(rev[node_id]); seenr=set()
        while q:
            n=q.popleft()
            if n in seenr: continue
            seenr.add(n); impacted.append(n); q.extend(rev[n])
        return ImpactResult(direct_dependencies=direct,transitive_dependencies=[x for x in seen if x not in direct],impacted_elements=impacted,maximum_depth=depth)
class DependencyAnalyzer:
    def __init__(self,cycle_detector,impact_analyzer): self.cycle_detector=cycle_detector; self.impact_analyzer=impact_analyzer
    def cycles(self,graph): return self.cycle_detector.detect(graph)
    def impact(self,graph,node_id): return self.impact_analyzer.analyze(graph,node_id)
