# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical-path analyzer imports and integration test assertions.
# Not guaranteed to be byte-identical to the lost original.
from pydantic import Field
from .models import LCOModel
from .graph_models import CriticalPath
from datetime import datetime, timezone
class NodeTiming(LCOModel):
    node_id:str; estimated_duration:float=0; earliest_start:float=0; earliest_finish:float=0; latest_start:float=0; latest_finish:float=0; total_slack:float=0; free_slack:float=0; critical:bool=False
    @property
    def duration(self) -> float:
        return self.estimated_duration
class Bottleneck(LCOModel): node_id:str; reason:str=''; duration:float=0
class WorkflowDuration(LCOModel): minimum_duration:float=0
class CriticalPathStatistics(LCOModel): critical_path_length:int=0; workflow_duration_estimate:float=0; critical_nodes:int=0; bottleneck_count:int=0; average_slack:float=0; max_slack:float=0; analysis_duration_ms:float=0
class CriticalPathReport(LCOModel):
    workflow_id:str; critical_path:CriticalPath; duration:WorkflowDuration; timings:dict[str,NodeTiming]=Field(default_factory=dict); bottlenecks:list[Bottleneck]=Field(default_factory=list); suggestions:list[str]=Field(default_factory=list); statistics:CriticalPathStatistics; metadata:dict=Field(default_factory=dict); analysis_id:str='analysis'; created_at:datetime=Field(default_factory=lambda: datetime.now(timezone.utc))
