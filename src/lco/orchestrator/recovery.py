# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-10 recovery contract.
from lco.core.execution_core_models import ExecutionSession,ExecutionState
class RecoveryManager:
    def interrupted(self,sessions:list[ExecutionSession])->list[ExecutionSession]:
        return [s.model_copy(update={'metadata':{**s.metadata,'recovery_required':True}}) for s in sessions if s.state in {ExecutionState.STARTED,ExecutionState.RUNNING,ExecutionState.WAITING,ExecutionState.PAUSED}]
