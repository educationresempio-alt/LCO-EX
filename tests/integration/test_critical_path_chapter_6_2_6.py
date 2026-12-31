"""WorkflowGraph, ExecutionPlan, Scheduler hint, report and metrics integration."""

from lco.core.scheduler_models import SchedulingPolicy
from lco.orchestrator.critical_path_analyzer import CriticalPathAnalyzer
from lco.orchestrator.scheduler_engine import SchedulerEngine
from lco.orchestrator.topological_planner import TopologicalPlanner
from tests.unit.test_critical_path_chapter_6_2_6 import graph


def test_graph_to_critical_path_report():
    report = CriticalPathAnalyzer().analyze_report(graph())
    assert report.workflow_id == "workflow" and report.critical_path.nodes


def test_execution_plan_to_duration_estimate():
    value = graph()
    plan = TopologicalPlanner().create_plan(value)
    assert CriticalPathAnalyzer().analyze_report(value, plan).duration.minimum_duration == 5


def test_scheduler_consumes_critical_path_hint_without_execution():
    value = graph()
    plan = TopologicalPlanner().create_plan(value)
    scheduler = SchedulerEngine(policy=SchedulingPolicy.CRITICAL_PATH)
    scheduler.initialize(plan)
    assert scheduler.queue.snapshot(SchedulingPolicy.CRITICAL_PATH).ordered_entries
    assert scheduler.statistics.dispatch_count == 0


def test_report_statistics_are_consistent():
    report = CriticalPathAnalyzer().analyze_report(graph())
    assert report.statistics.critical_path_length == len(report.critical_path.nodes)
    assert report.statistics.bottleneck_count == len(report.bottlenecks)
    assert report.statistics.analysis_duration_ms >= 0
