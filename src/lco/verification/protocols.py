# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py.
from typing import Protocol
from lco.core.verification_models import VerificationContext,VerificationStepResult,VerificationStepType
class VerificationStep(Protocol):
    @property
    def step_type(self)->VerificationStepType: ...
    def execute(self, context:VerificationContext, attempt:int)->VerificationStepResult: ...
