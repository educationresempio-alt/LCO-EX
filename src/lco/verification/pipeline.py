# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py.
from lco.core.exceptions import VerificationValidationError
class VerificationPipeline:
    def __init__(self,steps):
        if not steps or len({id(s) for s in steps}) != len(steps): raise VerificationValidationError('pipeline must contain unique steps')
        self._steps=list(steps)
    def steps(self): return list(self._steps)
    def order(self): return [s.step_type for s in self._steps]
