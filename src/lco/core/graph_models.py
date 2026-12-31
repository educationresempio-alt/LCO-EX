# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dynamic_replanner.py and recovered orchestrator contracts.

import hashlib, json
from enum import StrEnum
from typing import Any
from pydantic import Field, field_validator
from .models import LCOModel
from .workflow_models import WorkflowTaskStatus

class GraphPriority(StrEnum):
    CRITICAL="CRITICAL"; HIGH="HIGH"; NORMAL="NORMAL"; LOW="LOW"
class GraphNodeType(StrEnum):
    START="START"; ANALYSIS="ANALYSIS"; PLANNING="PLANNING"; IMPLEMENTATION="IMPLEMENTATION"; TESTING="TESTING"; VALIDATION="VALIDATION"; APPROVAL="APPROVAL"; CHECKPOINT="CHECKPOINT"; REPORT="REPORT"; END="END"
class GraphNode(LCOModel):
    workflow_id: str; node_id: str; correlation_id: str; task_id: str; name: str; type: GraphNodeType; priority: GraphPriority=GraphPriority.NORMAL; status: WorkflowTaskStatus=WorkflowTaskStatus.PENDING; estimated_duration: float=0.0; metadata: dict[str,Any]=Field(default_factory=dict)
class GraphEdge(LCOModel):
    edge_id: str; source_node: str; target_node: str; dependency_type: str='HARD'; condition: str|None=None; metadata: dict[str,Any]=Field(default_factory=dict)
class WorkflowGraph(LCOModel):
    workflow_id: str; name: str; correlation_id: str; nodes: dict[str,GraphNode]=Field(default_factory=dict); edges: dict[str,GraphEdge]=Field(default_factory=dict); metadata: dict[str,Any]=Field(default_factory=dict)
    @field_validator('nodes',mode='before')
    @classmethod
    def nodes_map(cls,v): return {x.node_id:x for x in v} if isinstance(v,list) else v
    @field_validator('edges',mode='before')
    @classmethod
    def edges_map(cls,v): return {x.edge_id:x for x in v} if isinstance(v,list) else v
    @property
    def node_list(self): return list(self.nodes.values())
    @node_list.setter
    def node_list(self,value): self.nodes={x.node_id:x for x in value}
    @property
    def edge_list(self): return list(self.edges.values())
    @edge_list.setter
    def edge_list(self,value): self.edges={x.edge_id:x for x in value}
    def definition(self): return self.model_dump(mode='json')
    @property
    def checksum(self): return hashlib.sha256(json.dumps(self.definition(),sort_keys=True).encode()).hexdigest()
class CriticalPath(LCOModel):
    nodes: list[str]=Field(default_factory=list)

class ExecutionPlan(LCOModel):
    ordered_nodes: list[str]=Field(default_factory=list)
    workflow_id: str = ""
    critical_path: CriticalPath = Field(default_factory=CriticalPath)
    ready_items: list[GraphNode] = Field(default_factory=list)
