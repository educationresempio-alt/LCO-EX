# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: execution_core_coordinator.py.
from datetime import datetime, timezone
from lco.core.execution_core_models import ExecutionSession,ExecutionState
class ExecutionLifecycle:
    _allowed={ExecutionState.CREATED:{ExecutionState.INITIALIZED,ExecutionState.CANCELLED},ExecutionState.INITIALIZED:{ExecutionState.READY},ExecutionState.READY:{ExecutionState.STARTED,ExecutionState.CANCELLED},ExecutionState.STARTED:{ExecutionState.RUNNING},ExecutionState.RUNNING:{ExecutionState.WAITING,ExecutionState.PAUSED,ExecutionState.COMPLETED,ExecutionState.FAILED,ExecutionState.CANCELLED},ExecutionState.WAITING:{ExecutionState.RUNNING,ExecutionState.CANCELLED},ExecutionState.PAUSED:{ExecutionState.RUNNING,ExecutionState.CANCELLED}}
    def transition(self,session,target):
        if target not in self._allowed.get(session.state,set()): raise ValueError(f'invalid execution transition: {session.state} -> {target}')
        return session.model_copy(update={'state':target,'updated_at':datetime.now(timezone.utc)})
