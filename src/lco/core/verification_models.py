# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py imports.

from datetime import datetime, timezone
from enum import StrEnum
from uuid import uuid4
from pydantic import Field
from .models import LCOModel
class VerificationStepType(StrEnum):
    COMPILE='COMPILE'; UNIT_TEST='UNIT_TEST'; INTEGRATION_TEST='INTEGRATION_TEST'; LINT='LINT'; TYPE_CHECK='TYPE_CHECK'; ARCHITECTURE_CHECK='ARCHITECTURE_CHECK'; SECURITY_CHECK='SECURITY_CHECK'; GIT_CHECK='GIT_CHECK'; DOCUMENTATION_CHECK='DOCUMENTATION_CHECK'
class FailureType(StrEnum): COMPILATION_ERROR='COMPILATION_ERROR'; TEST_ERROR='TEST_ERROR'; LINT_ERROR='LINT_ERROR'; TYPE_CHECK_ERROR='TYPE_CHECK_ERROR'; ARCHITECTURE_ERROR='ARCHITECTURE_ERROR'; DOCUMENTATION_ERROR='DOCUMENTATION_ERROR'; GIT_ERROR='GIT_ERROR'; SECURITY_ERROR='SECURITY_ERROR'; UNKNOWN_ERROR='UNKNOWN_ERROR'
class VerificationContext(LCOModel): execution_id:str=''; workflow_id:str=''; metadata:dict=Field(default_factory=dict)
class VerificationPolicy(LCOModel): maximum_attempts:int=2; allow_simple_retry:bool=True; allow_auto_repair:bool=True; stop_on_unrecoverable:bool=True
class VerificationStepResult(LCOModel):
    step:VerificationStepType; passed:bool; attempt:int=1; retryable:bool=True; output:str=''; errors:list[str]=Field(default_factory=list); duration_ms:float=0; metadata:dict=Field(default_factory=dict)
class FailureAnalysis(LCOModel): step:VerificationStepType; failure_type:FailureType; repairable:bool=False; message:str=''
class VerificationSession(LCOModel): verification_id:str=Field(default_factory=lambda:str(uuid4())); execution_id:str=''; workflow_id:str=''; created_at:datetime=Field(default_factory=lambda:datetime.now(timezone.utc))
class VerificationReport(LCOModel): verification_id:str; execution_id:str; workflow_id:str; started_at:datetime; completed_at:datetime; duration_ms:float; quality_gate_passed:bool; results:list[VerificationStepResult]; failures:list[FailureAnalysis]; retry_count:int=0; repair_count:int=0
class VerificationStatistics(LCOModel): verification_count:int=0; passed_count:int=0; failed_count:int=0; retry_count:int=0; repaired_count:int=0; unrecoverable_failures:int=0; average_verification_ms:float=0
