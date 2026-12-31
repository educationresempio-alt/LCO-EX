# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: dependency graph test constructor and event assertions.

from pydantic import BaseModel,Field
from lco.core.events import Event
from .dependency_analysis import Cycle
class DependencyStatistics(BaseModel): node_count:int=0; edge_count:int=0; dependency_count:int=0; cycle_count:int=0; unresolved_references:int=0; average_graph_build_ms:float=0
class DependencyReport(BaseModel): graph:object; cycles:list[Cycle]=Field(default_factory=list); statistics:DependencyStatistics
class DependencyGraphEngine:
    def __init__(self,builder,repository,analyzer,validator,bus,logger=None): self.builder=builder; self.repository=repository; self.analyzer=analyzer; self.validator=validator; self.bus=bus; self.logger=logger
    def _emit(self,t): self.bus.publish(Event(event_type=t))
    def build(self,repository_id,sources):
        self._emit('DependencyGraphBuildingStarted'); graph=self.builder.build(repository_id,sources); self._emit('DependencyResolved'); self.validator.validate(graph); self._emit('DependencyValidated'); cycles=self.analyzer.cycles(graph); [self._emit('CycleDetected') for _ in cycles]; modules={n.name for n in graph.nodes if n.kind.value=='MODULE'}; unresolved={e.target_id for e in graph.edges if e.target_id.startswith('module:') and e.target_id[7:] not in modules}; stats=DependencyStatistics(node_count=len(graph.nodes),edge_count=len(graph.edges),dependency_count=sum(1 for e in graph.edges if e.kind.value!='CONTAINS'),cycle_count=len(cycles),unresolved_references=len(unresolved)); self.repository.save(graph); self._emit('DependencyGraphBuilt');
        if self.logger: self.logger.info('DependencyGraphBuilt',extra={'event':'DependencyGraphBuilt','repository_id':repository_id,'node_count':len(graph.nodes)})
        return DependencyReport(graph=graph,cycles=cycles,statistics=stats)
    def analyze_impact(self,graph,node_id): result=self.analyzer.impact(graph,node_id); self._emit('ImpactAnalysisCompleted'); return result
