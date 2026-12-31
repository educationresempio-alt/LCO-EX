# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_execution_finalization_chapter_7_8.py.
from lco.core.finalization_models import FinalizationReport,FinalizationStatistics,QualityGateResult
class ExecutionFinalizer:
    def __init__(self,validator,readiness,event_bus): self.validator=validator; self.readiness=readiness; self.event_bus=event_bus
    def finalize(self,request):
        self.validator.validate_request(request)
        passed=all(x.passed for x in request.gate_results)
        quality=QualityGateResult(gate=request.gate_results[0].gate,passed=passed,score=100.0 if passed else 0.0,evidence='all gates evaluated')
        stats=FinalizationStatistics(failed_tests=request.failed_tests,quality_score=100.0 if quality.passed else 0.0,documentation_score=100.0 if set(request.required_documents)<=set(request.available_documents) else 0.0)
        ready=self.readiness.check(request,quality,stats)
        report=FinalizationReport(release_ready=ready,components=request.components,statistics=stats,quality_gate=quality,residual_issues=[] if ready else ['quality gate failed'])
        self.validator.validate_report(report); return report
