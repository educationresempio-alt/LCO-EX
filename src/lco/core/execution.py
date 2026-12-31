# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: application/controller.py.
from enum import StrEnum
from pydantic import Field
from .models import LCOModel
class ApprovalScope(StrEnum): PLAN='PLAN'; IMPLEMENTATION='IMPLEMENTATION'; ESCALATION='ESCALATION'
class ApprovalDecision(LCOModel): approved:bool; approved_by:str=''; approved_at:str=''; comment:str=''; scope:ApprovalScope=ApprovalScope.PLAN
