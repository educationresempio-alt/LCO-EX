# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-12 single-task planning contract.
from uuid import uuid4
from lco.core.models import TaskRequest
from lco.core.planning_models import ExecutionPlanModel,WorkUnit,PlanState
class PlanningEngine:
    def create_plan(self,request:TaskRequest)->ExecutionPlanModel:
        if not request.title.strip(): raise ValueError('task title is required')
        unit=WorkUnit(unit_id=request.task_id or str(uuid4()),task_id=request.task_id or str(uuid4()),title=request.title,priority=request.priority)
        return ExecutionPlanModel(plan_id=str(uuid4()),request=request,units=[unit],state=PlanState.READY)
    def validate(self,plan):
        ids={u.unit_id for u in plan.units}
        if len(ids)!=len(plan.units) or any(d not in ids for u in plan.units for d in u.dependencies): raise ValueError('invalid execution plan')
        return plan
