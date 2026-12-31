# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-12 planning contract.
from enum import StrEnum
from pydantic import Field
from .models import LCOModel,TaskRequest
class PlanState(StrEnum): CREATED='CREATED'; READY='READY'; FAILED='FAILED'; COMPLETED='COMPLETED'
class WorkUnit(LCOModel): unit_id:str; task_id:str; title:str; priority:str='NORMAL'; dependencies:list[str]=Field(default_factory=list); order:int=0
class ExecutionPlanModel(LCOModel): plan_id:str; request:TaskRequest; units:list[WorkUnit]=Field(default_factory=list); state:PlanState=PlanState.CREATED; errors:list[str]=Field(default_factory=list)
