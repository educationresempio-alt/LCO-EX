from pathlib import Path

from lco.ai.context import ContextSelectionPolicy, ContextSufficiencyCheck, PlanContextBuilder, QueryExpansionPolicy
from lco.knowledge import KnowledgeIndexLoader


def test_context_selection_has_sources_and_limits() -> None:
    builder = PlanContextBuilder(KnowledgeIndexLoader(Path(__file__).parents[2]), ContextSelectionPolicy(max_records=1, max_chars=500))
    trace = builder.build("memory closure")
    assert trace.sufficient and trace.selected_count <= 1 and trace.citations


def test_project_snapshot_contains_policy() -> None:
    snapshot = PlanContextBuilder(KnowledgeIndexLoader(Path(__file__).parents[2])).snapshot()
    assert snapshot.version and "show_status" in snapshot.policy


def test_context_expansion_is_single_bounded_attempt() -> None:
    trace, report = PlanContextBuilder(KnowledgeIndexLoader(Path(__file__).parents[2])).build_with_expansion("CoreEngine status", QueryExpansionPolicy(max_attempts=1, max_terms=2))
    assert report.attempts <= 1 and trace.expansion_attempts <= 1
    assert ContextSufficiencyCheck().evaluate(trace) == trace.sufficient
    assert trace.selected_count <= 5


def test_context_cache_ranking_and_deduplication() -> None:
    builder = PlanContextBuilder(KnowledgeIndexLoader(Path(__file__).parents[2]))
    first = builder.build("CoreEngine status")
    second = builder.build("CoreEngine status")
    assert first.selected_count == second.selected_count
    assert builder.metrics["cache_hits"] > 0
    assert len({item.evidence_id for item in first.evidence}) == first.selected_count
