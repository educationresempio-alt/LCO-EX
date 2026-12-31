# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered repository test contract.

from copy import deepcopy
class DependencyRepository:
    def __init__(self): self._graphs={}
    def save(self, graph): self._graphs[graph.repository_id]=deepcopy(graph)
    def get(self, repository_id): return deepcopy(self._graphs.get(repository_id))
