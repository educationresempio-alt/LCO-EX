from lco.core.event_bus import EventBus
from lco.core.finalization_models import (
    FinalizationRequest,
    QualityGateName,
    QualityGateResult,
)
from lco.finalization.finalizer import ExecutionFinalizer
from lco.finalization.readiness import ReleaseReadinessChecker
from lco.finalization.validator import FinalizationValidator


def test_execution_engine_release_evidence_produces_ready_report():
    gates = [
        QualityGateResult(gate=gate, passed=True, evidence="verified") for gate in QualityGateName
    ]
    report = ExecutionFinalizer(
        FinalizationValidator(), ReleaseReadinessChecker(), EventBus()
    ).finalize(
        FinalizationRequest(
            components=[
                "ExecutionCore",
                "ExecutorFramework",
                "LocalAIProvider",
                "CollaborationEngine",
                "PromptEngine",
                "ExecutionMonitor",
                "VerificationEngine",
            ],
            gate_results=gates,
            total_modules=220,
            total_classes=150,
            total_tests=475,
            passed_tests=475,
            failed_tests=0,
            required_documents=["README", "ARCHITECTURE"],
            available_documents=["README", "ARCHITECTURE"],
            benchmarks={"suite_seconds": 5.2},
        )
    )
    assert report.release_ready is True
    assert len(report.components) == 7
    assert report.statistics.failed_tests == 0
