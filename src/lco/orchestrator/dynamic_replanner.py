# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dynamic_replanner.py and change detector contract.
from lco.core.replanning_models import ReplanningPolicy, ReplanningTrigger, WorkflowDiff, NodeModification
from .change_detector import ChangeDetector
from .graph_observer import GraphObserver
from pydantic import Field
from lco.core.models import LCOModel
class _Plan(LCOModel):
    topological_order:list[str]
class ReplanningReport(LCOModel):
    replanned:bool; diff:WorkflowDiff; updated_plan:_Plan|None=None; preserved_completed_tasks:list[str]=Field(default_factory=list); reason:str=''; affected_tasks:list[str]=Field(default_factory=list)
class DynamicReplanner:
    def __init__(self,observer=None): self.observer=observer or GraphObserver()
    def replan(self,current,proposed,trigger=ReplanningTrigger.PRIORITY_CHANGED,policy=ReplanningPolicy.ALWAYS,reason=''):
        detector=ChangeDetector(); diff=detector.detect(current,proposed)
        changed=bool(diff.added_tasks or diff.removed_tasks or diff.modified_tasks or getattr(diff,'added_dependencies',[]))
        allowed=policy is not ReplanningPolicy.NEVER and (policy is ReplanningPolicy.ALWAYS or (policy is ReplanningPolicy.ON_FAILURE and trigger is ReplanningTrigger.TASK_FAILED) or (policy is ReplanningPolicy.ON_PRIORITY_CHANGE and trigger is ReplanningTrigger.PRIORITY_CHANGED))
        if not changed or not allowed: return ReplanningReport(replanned=False,diff=diff,preserved_completed_tasks=[],reason=reason)
        proposed.validate()
        self.observer.record(current.workflow_id,current.correlation_id,'ReplanningRequested','request'); self.observer.record(current.workflow_id,current.correlation_id,'WorkflowDiffGenerated','diff'); self.observer.record(current.workflow_id,current.correlation_id,'ReplanningStarted','start')
        preserved=[]
        for nid,node in list(current.nodes.items()):
            if getattr(node,'status',None).value=='COMPLETED': preserved.append(nid); continue
            if nid in proposed.nodes: current.nodes[nid]=proposed.nodes[nid]
            elif nid not in proposed.nodes: current.nodes.pop(nid)
        for nid,node in proposed.nodes.items():
            if nid not in current.nodes: current.nodes[nid]=node
        current.edges=proposed.edges.copy(); current.metadata.update({k:v for k,v in proposed.metadata.items() if k not in ('events','metrics','checkpoints')}); current.validate()
        self.observer.record(current.workflow_id,current.correlation_id,'WorkflowUpdated','update'); self.observer.record(current.workflow_id,current.correlation_id,'PlanUpdated','plan'); self.observer.record(current.workflow_id,current.correlation_id,'ReplanningCompleted','complete')
        indegree={n:0 for n in current.nodes}; adj={n:[] for n in current.nodes}
        for edge in current.edges.values():
            if edge.source_node in adj and edge.target_node in indegree: adj[edge.source_node].append(edge.target_node); indegree[edge.target_node]+=1
        ready=sorted(n for n,d in indegree.items() if d==0); order=[]
        while ready:
            n=ready.pop(0); order.append(n)
            for target in sorted(adj[n]):
                indegree[target]-=1
                if indegree[target]==0: ready.append(target); ready.sort()
        return ReplanningReport(replanned=True,diff=diff,updated_plan=_Plan(topological_order=order),preserved_completed_tasks=preserved,reason=reason,affected_tasks=sorted(set(diff.added_tasks+diff.removed_tasks+[x.node_id for x in diff.modified_tasks])))
