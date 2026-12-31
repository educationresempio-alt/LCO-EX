# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical path planner contract.
class TopologicalSorter:
    def sort(self, graph):
        indegree={n:0 for n in graph.nodes}; adj={n:[] for n in graph.nodes}
        for e in graph.edges.values():
            if e.source_node not in adj or e.target_node not in indegree:
                raise ValueError('invalid graph edge')
            adj[e.source_node].append(e.target_node); indegree[e.target_node]+=1
        ready=sorted(n for n,d in indegree.items() if d==0); out=[]
        while ready:
            n=ready.pop(0); out.append(n)
            for t in sorted(adj[n]): indegree[t]-=1; ready.extend([t] if indegree[t]==0 else []); ready.sort()
        if len(out)!=len(indegree): raise ValueError('cycle detected')
        return out
