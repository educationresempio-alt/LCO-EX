"""Critical Path Method analysis, bottlenecks, metrics and optimization report."""

import logging
from time import perf_counter

from lco.core.critical_path_models import (
    Bottleneck,
    CriticalPathReport,
    CriticalPathStatistics,
    NodeTiming,
)
from lco.core.graph_models import CriticalPath, ExecutionPlan

from .bottleneck_detector import BottleneckDetector
from .critical_path_validator import CriticalPathValidator
from .duration_estimator import DurationEstimator
from .graph_observer import GraphObserver
from .optimization_advisor import OptimizationAdvisor
from .path_calculator import PathCalculator
from .slack_calculator import SlackCalculator
from .topological_planner import TopologicalPlanner
from .topological_sorter import TopologicalSorter
from .workflow_graph import WorkflowGraph


class CriticalPathAnalyzer:
    def __init__(
        self,
        sorter: TopologicalSorter | None = None,
        observer: GraphObserver | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.sorter = sorter or TopologicalSorter()
        self.paths = PathCalculator(self.sorter)
        self.slack = SlackCalculator(self.sorter)
        self.durations = DurationEstimator()
        self.bottlenecks = BottleneckDetector()
        self.advisor = OptimizationAdvisor()
        self.validator = CriticalPathValidator()
        self.observer = observer or GraphObserver()
        self.logger = logger or logging.getLogger("lco.critical-path")

    def analyze(self, graph: WorkflowGraph) -> CriticalPath:
        """Preserve the resolver-facing CriticalPath contract."""
        return self.paths.calculate(graph)

    def analyze_report(
        self, graph: WorkflowGraph, plan: ExecutionPlan | None = None
    ) -> CriticalPathReport:
        started = perf_counter()
        self._event(graph, "CriticalPathStarted", "start", started)
        resolved_plan = plan or TopologicalPlanner().create_plan(graph)
        path = self.paths.calculate(graph)
        timings = self.slack.calculate(graph)
        duration = self.durations.estimate(resolved_plan, timings)
        bottlenecks = self.bottlenecks.detect(graph, timings)
        suggestions = self.advisor.suggest(timings, bottlenecks)
        stats = self._statistics(path, timings, bottlenecks, duration.minimum_duration, started)
        report = CriticalPathReport(
            workflow_id=graph.workflow_id,
            critical_path=path,
            duration=duration,
            timings=timings,
            bottlenecks=bottlenecks,
            suggestions=suggestions,
            statistics=stats,
            metadata={"algorithm": "Critical Path Method", "scheduler_hint_only": True},
        )
        self.validator.validate(graph, report)
        self._publish_results(graph, report, started)
        self._log(graph, report)
        return report

    @staticmethod
    def _statistics(
        path: CriticalPath,
        timings: dict[str, NodeTiming],
        bottlenecks: list[Bottleneck],
        duration: float,
        started: float,
    ) -> CriticalPathStatistics:
        slack_values = [item.total_slack for item in timings.values()]
        return CriticalPathStatistics(
            critical_path_length=len(path.nodes),
            workflow_duration_estimate=duration,
            critical_nodes=sum(item.critical for item in timings.values()),
            bottleneck_count=len(bottlenecks),
            average_slack=sum(slack_values) / max(1, len(slack_values)),
            max_slack=max(slack_values, default=0),
            analysis_duration_ms=(perf_counter() - started) * 1000,
        )

    def _publish_results(
        self, graph: WorkflowGraph, report: CriticalPathReport, started: float
    ) -> None:
        self._event(graph, "CriticalPathCalculated", "calculate", started)
        self._event(graph, "WorkflowDurationEstimated", "duration", started)
        if report.bottlenecks:
            self._event(graph, "BottleneckDetected", "bottleneck", started)
        if report.suggestions:
            self._event(graph, "OptimizationSuggested", "optimize", started)
        self._event(graph, "CriticalPathReportGenerated", "report", started)

    def _event(self, graph: WorkflowGraph, event_type: str, operation: str, started: float) -> None:
        self.observer.record(
            workflow_id=graph.workflow_id,
            correlation_id=graph.correlation_id,
            event_type=event_type,
            operation=operation,
            succeeded=True,
            started=started,
        )

    def _log(self, graph: WorkflowGraph, report: CriticalPathReport) -> None:
        self.logger.info(
            "critical path analysis completed",
            extra={
                "workflow_id": graph.workflow_id,
                "analysis_id": report.analysis_id,
                "analysis_duration_ms": report.statistics.analysis_duration_ms,
                "workflow_duration": report.duration.minimum_duration,
                "critical_nodes": report.statistics.critical_nodes,
                "bottleneck_count": report.statistics.bottleneck_count,
                "timestamp": report.created_at.isoformat(),
            },
        )
