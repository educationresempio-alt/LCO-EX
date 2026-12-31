# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical-path integration contract.
from lco.core.scheduler_models import SchedulingPolicy
from lco.core.models import TaskRequest
from lco.core.execution_result import TaskResult,TaskResultStatus
class _Queue:
    def __init__(self): self._items=[]
    def snapshot(self,policy): return type('Snapshot',(),{'ordered_entries':list(self._items)})()
class _Stats:
    dispatch_count=0
class SchedulerEngine:
    def __init__(self,policy=SchedulingPolicy.PRIORITY,executor=None): self.policy=policy; self.executor=executor; self.queue=_Queue(); self.statistics=_Stats()
    def initialize(self,plan): self.queue._items=list(getattr(plan,'ordered_nodes',[])); return self
    def submit(self,request:TaskRequest)->TaskResult:
        if not request.task_id: return TaskResult(task_id='',status=TaskResultStatus.FAILED,summary='invalid task request',errors=['task_id is required'])
        if self.executor is None: return TaskResult(task_id=request.task_id,status=TaskResultStatus.UNAVAILABLE,summary='executor unavailable',errors=['no executor configured'])
        self.statistics.dispatch_count += 1
        return self.executor.execute(request)
