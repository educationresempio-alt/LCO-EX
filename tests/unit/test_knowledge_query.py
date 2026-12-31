import json
from pathlib import Path

import pytest

from lco.knowledge import (
    ChapterQuery,
    ComponentQuery,
    DependencyQuery,
    KnowledgeIndexLoader,
    KnowledgeIndexError,
    KnowledgeSchemaError,
    RequirementQuery,
    TraceabilityQuery,
)


ROOT = Path(__file__).parents[2]


def test_load_and_validate_index() -> None:
    payload = KnowledgeIndexLoader(ROOT).load()
    assert payload["schema"] == "lco.knowledge.v1"


def test_chapter_and_requirement_queries() -> None:
    loader = KnowledgeIndexLoader(ROOT)
    assert any(item.identifier == "9.9" for item in ChapterQuery(loader).list())
    result = RequirementQuery(loader).get("LCO-CH-9.9-CLOSURE-001")
    assert result.status == "FROZEN"


def test_component_dependency_and_traceability_queries() -> None:
    loader = KnowledgeIndexLoader(ROOT)
    assert ComponentQuery(loader).find("dependency")
    assert DependencyQuery(loader).find("Verification")
    assert TraceabilityQuery(loader).for_requirement("LCO-CH-8.3-DEP-001")


def test_text_search_and_missing_requirement() -> None:
    loader = KnowledgeIndexLoader(ROOT)
    assert TraceabilityQuery(loader).search("memory")
    with pytest.raises(KnowledgeIndexError):
        RequirementQuery(loader).get("missing")


def test_corrupt_index_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "knowledge_index.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "requirements_traceability.csv").write_text("requirement_id\n", encoding="utf-8")
    with pytest.raises(KnowledgeSchemaError):
        KnowledgeIndexLoader(tmp_path).load()


def test_missing_traceability_reference_is_rejected(tmp_path: Path) -> None:
    payload = {"schema": "lco.knowledge.v1", "requirements": []}
    (tmp_path / "knowledge_index.json").write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(KnowledgeSchemaError):
        KnowledgeIndexLoader(tmp_path).traceability()


def test_default_loader_includes_knowledge_files():
    loader = KnowledgeIndexLoader()
    for name in ("dependency_map.md", "knowledge_index.json", "requirements_traceability.csv"):
        assert (loader.root / name).read_bytes() == (ROOT / name).read_bytes()
    assert loader.load()["requirements"]
    assert loader.traceability()
