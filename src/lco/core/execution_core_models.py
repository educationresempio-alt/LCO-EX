# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: execution_core_coordinator.py and execution_factory.py.
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from pydantic import Field
from .models import LCOModel
class ExecutionState(StrEnum): CREATED='CREATED'; INITIALIZED='INITIALIZED'; READY='READY'; STARTED='STARTED'; RUNNING='RUNNING'; WAITING='WAITING'; PAUSED='PAUSED'; COMPLETED='COMPLETED'; FAILED='FAILED'; CANCELLED='CANCELLED'
class ExecutionContext(LCOModel): workflow_id:str; task_id:str; node_id:str; variables:dict[str,Any]=Field(default_factory=dict); configuration:dict[str,Any]=Field(default_factory=dict); runtime_data:dict[str,Any]=Field(default_factory=dict); metadata:dict[str,Any]=Field(default_factory=dict)
class ExecutionSession(LCOModel): session_id:str; workflow_id:str; task_id:str; execution_id:str; created_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); updated_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc)); state:ExecutionState=ExecutionState.CREATED; metadata:dict[str,Any]=Field(default_factory=dict); correlation_id:str=''; result: Any = None
