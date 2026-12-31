# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: orchestrator/workflow_history.py.
from datetime import datetime
from typing import Any
from pydantic import Field
from .models import LCOModel
from .events import Event
class WorkflowHistory(LCOModel): workflow_id:str; events:list[Event]=Field(default_factory=list); state_sequence:list[str]=Field(default_factory=list); task_sequence:list[str]=Field(default_factory=list)
class AuditEntry(LCOModel): audit_id:str; workflow_id:str; correlation_id:str=''; timestamp:datetime; action:str; actor:str=''; event_id:str=''; details:dict[str,Any]=Field(default_factory=dict)
class AuditTrail(LCOModel): workflow_id:str; entries:list[AuditEntry]=Field(default_factory=list)
