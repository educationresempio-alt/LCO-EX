# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_execution_finalization_chapter_7_8.py and finalization validator.
from enum import StrEnum
from pydantic import Field
from .models import LCOModel
class QualityGateName(StrEnum): COMPILE='COMPILE'; UNIT_TEST='UNIT_TEST'; INTEGRATION_TEST='INTEGRATION_TEST'; LINT='LINT'; TYPE_CHECK='TYPE_CHECK'; ARCHITECTURE='ARCHITECTURE'; SECURITY='SECURITY'; DOCUMENTATION='DOCUMENTATION'; GIT='GIT'
class QualityGateResult(LCOModel): gate:QualityGateName; passed:bool; evidence:str=''; score:float=0
class FinalizationRequest(LCOModel): components:list[str]; gate_results:list[QualityGateResult]; total_modules:int=0; total_classes:int=0; total_tests:int=0; passed_tests:int=0; failed_tests:int=0; required_documents:list[str]=Field(default_factory=list); available_documents:list[str]=Field(default_factory=list); benchmarks:dict[str,float]=Field(default_factory=dict)
class FinalizationStatistics(LCOModel): failed_tests:int=0; quality_score:float=0; documentation_score:float=0
class FinalizationReport(LCOModel): release_ready:bool; components:list[str]; statistics:FinalizationStatistics; quality_gate:QualityGateResult; residual_issues:list[str]=Field(default_factory=list)
