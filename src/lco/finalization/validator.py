"""Cross-validate finalization inputs, statistics and reports."""

from lco.core.exceptions import FinalizationValidationError
from lco.core.finalization_models import (
    FinalizationReport,
    FinalizationRequest,
    QualityGateName,
)


class FinalizationValidator:
    def validate_request(self, request: FinalizationRequest) -> None:
        gates = [result.gate for result in request.gate_results]
        if len(gates) != len(set(gates)) or set(gates) != set(QualityGateName):
            raise FinalizationValidationError(
                "Exactly one result is required for every quality gate"
            )
        if request.passed_tests + request.failed_tests != request.total_tests:
            raise FinalizationValidationError("Test totals are inconsistent")
        if not request.components:
            raise FinalizationValidationError("Finalization component inventory is empty")
        if any(value < 0 for value in request.benchmarks.values()):
            raise FinalizationValidationError("Benchmark durations must not be negative")

    def validate_report(self, report: FinalizationReport) -> None:
        if report.statistics.quality_score != report.quality_gate.score:
            raise FinalizationValidationError("Report quality scores are inconsistent")
        if report.release_ready and (
            report.residual_issues
            or not report.quality_gate.passed
            or report.statistics.documentation_score < 100
        ):
            raise FinalizationValidationError("Release-ready report contains blocking evidence")
