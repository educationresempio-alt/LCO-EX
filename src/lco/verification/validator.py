# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py.
from lco.core.exceptions import VerificationValidationError
class VerificationValidator:
    def validate_pipeline(self,pipeline):
        if not pipeline.order() or len(set(pipeline.order())) != len(pipeline.order()): raise VerificationValidationError('invalid pipeline')
    def validate_report(self,report,pipeline):
        if len(report.results) < len(pipeline.order()): raise VerificationValidationError('incomplete report')
