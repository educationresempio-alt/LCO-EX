from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from lco.core.dependency_models import DependencyEdgeKind, DependencyNodeKind
from lco.core.event_bus import EventBus
from lco.core.exceptions import DependencyGraphValidationError
from lco.intelligence.ast_builder import ASTBuilder
from lco.intelligence.dependency_analysis import CycleDetector, DependencyAnalyzer, ImpactAnalyzer
from lco.intelligence.dependency_engine import DependencyGraphEngine
from lco.intelligence.dependency_graph import DependencyBuilder
from lco.intelligence.dependency_repository import DependencyRepository
from lco.intelligence.dependency_validator import DependencyValidator
from lco.intelligence.imports import ImportResolver
from lco.intelligence.language import LanguageDetector
from lco.intelligence.reference_resolver import ReferenceResolver
from lco.intelligence.source_parser import SourceParser
from lco.intelligence.symbols import SymbolExtractor


def parser() -> SourceParser:
    return SourceParser(LanguageDetector(), ASTBuilder(), SymbolExtractor(), ImportResolver())


def engine(
    bus: EventBus | None = None, logger: logging.Logger | None = None
) -> DependencyGraphEngine:
    return DependencyGraphEngine(
        DependencyBuilder(ReferenceResolver()),
        DependencyRepository(),
        DependencyAnalyzer(CycleDetector(), ImpactAnalyzer()),
        DependencyValidator(),
        bus or EventBus(),
        logger=logger,
    )


def source(root: Path, relative: str, content: str):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return parser().parse(path, root)


def build_three(root: Path):
    return engine().build(
        "repository-1",
        [
            source(
                root, "pkg/a.py", "from pkg.b import target\ndef caller():\n    return target()\n"
            ),
            source(root, "pkg/b.py", "import pkg.c\ndef target():\n    return 1\n"),
            source(root, "pkg/c.py", "VALUE = 1\n"),
        ],
    )


def test_builds_repository_package_file_module_and_symbol_nodes(tmp_path: Path):
    report = build_three(tmp_path)
    kinds = {node.kind for node in report.graph.nodes}
    assert {
        DependencyNodeKind.REPOSITORY,
        DependencyNodeKind.PACKAGE,
        DependencyNodeKind.FILE,
        DependencyNodeKind.MODULE,
        DependencyNodeKind.FUNCTION,
        DependencyNodeKind.SYMBOL,
    } <= kinds


def test_builds_contains_import_and_reference_edges(tmp_path: Path):
    report = build_three(tmp_path)
    kinds = {edge.kind for edge in report.graph.edges}
    assert DependencyEdgeKind.CONTAINS in kinds
    assert DependencyEdgeKind.IMPORTS in kinds
    assert DependencyEdgeKind.REFERENCES in kinds


def test_multiple_imports_are_resolved_without_duplicates(tmp_path: Path):
    sources = [
        source(tmp_path, "pkg/a.py", "import pkg.b\nimport pkg.c\nimport pkg.b\n"),
        source(tmp_path, "pkg/b.py", ""),
        source(tmp_path, "pkg/c.py", ""),
    ]
    report = engine().build("repository-1", sources)
    imports = [edge for edge in report.graph.edges if edge.kind is DependencyEdgeKind.IMPORTS]
    assert len(imports) == 2


def test_cycle_detector_reports_import_cycle(tmp_path: Path):
    report = engine().build(
        "repository-1",
        [
            source(tmp_path, "pkg/a.py", "import pkg.b\n"),
            source(tmp_path, "pkg/b.py", "import pkg.a\n"),
        ],
    )
    assert report.statistics.cycle_count == 1
    assert set(report.cycles[0].node_ids) == {"module:pkg.a", "module:pkg.b"}


def test_self_import_is_reported_as_cycle(tmp_path: Path):
    report = engine().build("repository-1", [source(tmp_path, "a.py", "import a\n")])
    assert report.cycles[0].node_ids == ["module:a"]


def test_impact_analysis_reports_direct_transitive_and_impacted_nodes(tmp_path: Path):
    graph = build_three(tmp_path).graph
    result = engine().analyze_impact(graph, "module:pkg.a")
    assert "module:pkg.b" in result.direct_dependencies
    assert "module:pkg.c" in result.transitive_dependencies
    assert result.maximum_depth == 2
    reverse = engine().analyze_impact(graph, "module:pkg.c")
    assert {"module:pkg.a", "module:pkg.b"} <= set(reverse.impacted_elements)


def test_unknown_impact_node_is_rejected(tmp_path: Path):
    graph = build_three(tmp_path).graph
    with pytest.raises(KeyError, match="Unknown"):
        engine().analyze_impact(graph, "module:missing")


def test_missing_import_increments_unresolved_references(tmp_path: Path):
    parsed = source(tmp_path, "app.py", "import package_that_cannot_exist_lco\n")
    report = engine().build("repository-1", [parsed])
    assert report.statistics.unresolved_references == 1


def test_graph_is_json_serializable_and_round_trips(tmp_path: Path):
    graph = build_three(tmp_path).graph
    encoded = graph.model_dump_json()
    restored = type(graph).model_validate_json(encoded)
    assert restored == graph
    json.loads(encoded)


def test_checksum_is_stable_for_same_structural_input(tmp_path: Path):
    sources = [source(tmp_path, "a.py", "x = 1\n")]
    first = engine().build("repository-1", sources).graph
    second = engine().build("repository-1", sources).graph
    assert first.checksum == second.checksum


def test_tampered_graph_checksum_is_rejected(tmp_path: Path):
    graph = build_three(tmp_path).graph
    changed = graph.nodes[0].model_copy(update={"name": "tampered"})
    tampered = graph.model_copy(update={"nodes": [changed, *graph.nodes[1:]]})
    with pytest.raises(DependencyGraphValidationError, match="checksum"):
        DependencyValidator().validate(tampered)


def test_orphan_edge_is_rejected(tmp_path: Path):
    graph = build_three(tmp_path).graph
    edge = graph.edges[0].model_copy(update={"target_id": "missing"})
    tampered = graph.model_copy(update={"edges": [edge, *graph.edges[1:]]})
    with pytest.raises(DependencyGraphValidationError, match="orphan"):
        DependencyValidator().validate(tampered)


def test_statistics_match_graph(tmp_path: Path):
    report = build_three(tmp_path)
    assert report.statistics.node_count == len(report.graph.nodes)
    assert report.statistics.edge_count == len(report.graph.edges)
    assert report.statistics.dependency_count > 0
    assert report.statistics.average_graph_build_ms >= 0


def test_required_events_are_emitted(tmp_path: Path):
    events = []
    bus = EventBus()
    bus.subscribe(None, events.append)
    graph_engine = engine(bus)
    report = graph_engine.build("repository-1", [source(tmp_path, "app.py", "x = 1\n")])
    graph_engine.analyze_impact(report.graph, "module:app")
    types = [event.event_type for event in events]
    assert types[:4] == [
        "DependencyGraphBuildingStarted",
        "DependencyResolved",
        "DependencyValidated",
        "DependencyGraphBuilt",
    ]
    assert types[-1] == "ImpactAnalysisCompleted"


def test_cycle_event_is_emitted(tmp_path: Path):
    events = []
    bus = EventBus()
    bus.subscribe(None, events.append)
    engine(bus).build(
        "repository-1",
        [
            source(tmp_path, "a.py", "import b\n"),
            source(tmp_path, "b.py", "import a\n"),
        ],
    )
    assert "CycleDetected" in [event.event_type for event in events]


def test_logging_contains_graph_context(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    logger = logging.getLogger("lco.test.dependency")
    with caplog.at_level(logging.INFO, logger=logger.name):
        engine(logger=logger).build("repository-1", [source(tmp_path, "app.py", "x = 1")])
    record = caplog.records[-1]
    assert record.event == "DependencyGraphBuilt"
    assert record.repository_id == "repository-1"
    assert record.node_count > 0


def test_dependency_repository_returns_defensive_copy(tmp_path: Path):
    repository = DependencyRepository()
    graph = build_three(tmp_path).graph
    repository.save(graph)
    loaded = repository.get("repository-1")
    assert loaded is not None
    loaded.nodes.clear()
    stored = repository.get("repository-1")
    assert stored is not None and stored.nodes
