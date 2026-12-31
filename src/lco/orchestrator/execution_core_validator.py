# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: execution_factory.py.
from lco.core.execution_core_models import ExecutionContext,ExecutionSession
class ExecutionValidator:
    def validate_session(self,session,context):
        if session.workflow_id!=context.workflow_id or session.task_id!=context.task_id: raise ValueError('session/context mismatch')
        if not session.session_id or not session.execution_id: raise ValueError('execution identifiers required')
        if not context.node_id: raise ValueError('node identifier required')
