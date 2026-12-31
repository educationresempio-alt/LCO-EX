# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_verification_engine_chapter_7_7.py.
from lco.core.verification_models import FailureAnalysis,FailureType
class FailureAnalyzer:
    def analyze(self,result):
        if result.metadata.get('unexpected_exception'):
            return FailureAnalysis(step=result.step,failure_type=FailureType.UNKNOWN_ERROR,repairable=False,message='unexpected exception')
        mapping={'COMPILE':'COMPILATION_ERROR','UNIT_TEST':'TEST_ERROR','INTEGRATION_TEST':'TEST_ERROR','LINT':'LINT_ERROR','TYPE_CHECK':'TYPE_CHECK_ERROR','ARCHITECTURE_CHECK':'ARCHITECTURE_ERROR','DOCUMENTATION_CHECK':'DOCUMENTATION_ERROR','GIT_CHECK':'GIT_ERROR','SECURITY_CHECK':'SECURITY_ERROR'}
        kind=FailureType(mapping.get(result.step.value,'UNKNOWN_ERROR'))
        return FailureAnalysis(step=result.step,failure_type=kind,repairable=result.retryable,message='; '.join(result.errors))
