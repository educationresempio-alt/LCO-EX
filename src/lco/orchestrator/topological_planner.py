# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical-path integration contract.
from lco.core.graph_models import ExecutionPlan
from .graph_validator import GraphValidator
from .topological_sorter import TopologicalSorter
class TopologicalPlanner:
    def create_plan(self,graph):
        GraphValidator().validate(graph)
        return ExecutionPlan(ordered_nodes=TopologicalSorter().sort(graph))
