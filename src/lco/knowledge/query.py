"""Typed, local-only queries over the KB-01 JSON/CSV/Markdown artifacts."""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable


class KnowledgeIndexError(ValueError):
    """Base error for invalid or unavailable Knowledge Base data."""


class KnowledgeSchemaError(KnowledgeIndexError):
    """Raised when an index or traceability row violates its schema."""


@dataclass(frozen=True)
class KnowledgeSearchResult:
    kind: str
    identifier: str
    title: str
    status: str
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "id": self.identifier, "title": self.title,
                "status": self.status, "details": self.details}


class KnowledgeIndexLoader:
    """Load and validate KB artifacts from an explicit or repository root."""

    def __init__(self, root: Path | None = None, *, cache: bool = True) -> None:
        self.root = (root or Path(__file__).resolve().parent).resolve()
        self.cache = cache

    def load(self) -> dict[str, Any]:
        payload = _load_json(self.root / "knowledge_index.json", self.cache)
        if payload.get("schema") != "lco.knowledge.v1":
            raise KnowledgeSchemaError("unsupported Knowledge Base schema")
        if not isinstance(payload.get("requirements"), list):
            raise KnowledgeSchemaError("requirements must be a list")
        for item in payload["requirements"]:
            if not isinstance(item, dict) or not all(k in item for k in ("id", "chapter", "title", "status")):
                raise KnowledgeSchemaError("requirement entry is incomplete")
        return payload

    def traceability(self) -> list[dict[str, str]]:
        path = self.root / "requirements_traceability.csv"
        if not path.exists():
            raise KnowledgeSchemaError(f"traceability file missing: {path}")
        with path.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        required = {"requirement_id", "requirement", "component", "test", "file", "status"}
        if not rows or not required.issubset(rows[0]):
            raise KnowledgeSchemaError("traceability header is incomplete")
        return rows


def _load_json(path: Path, use_cache: bool) -> dict[str, Any]:
    if not path.exists():
        raise KnowledgeIndexError(f"knowledge index missing: {path}")
    if use_cache:
        return _cached_json(str(path), path.stat().st_mtime_ns)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KnowledgeSchemaError(f"invalid knowledge index: {path}") from exc


@lru_cache(maxsize=8)
def _cached_json(path: str, mtime_ns: int) -> dict[str, Any]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KnowledgeSchemaError(f"invalid knowledge index: {path}") from exc


def _results(items: Iterable[KnowledgeSearchResult]) -> list[KnowledgeSearchResult]:
    return sorted(items, key=lambda item: (item.kind, item.identifier))


class RequirementQuery:
    def __init__(self, loader: KnowledgeIndexLoader) -> None:
        self.loader = loader

    def get(self, identifier: str) -> KnowledgeSearchResult:
        for item in self.loader.load()["requirements"]:
            if item["id"] == identifier:
                return KnowledgeSearchResult("requirement", item["id"], item["title"], item["status"], item)
        raise KnowledgeIndexError(f"requirement not found: {identifier}")


class ChapterQuery:
    def __init__(self, loader: KnowledgeIndexLoader) -> None:
        self.loader = loader

    def list(self) -> list[KnowledgeSearchResult]:
        payload = self.loader.load()
        chapters = set(payload.get("chapters", []))
        chapters.update(item["chapter"] for item in payload["requirements"])
        return _results(KnowledgeSearchResult("chapter", chapter, f"Chapter {chapter}", "INDEXED") for chapter in chapters)


class ComponentQuery:
    def __init__(self, loader: KnowledgeIndexLoader) -> None:
        self.loader = loader

    def find(self, name: str) -> list[KnowledgeSearchResult]:
        needle = name.casefold()
        output: list[KnowledgeSearchResult] = []
        for item in self.loader.load()["requirements"]:
            text = json.dumps(item, sort_keys=True)
            if needle in text.casefold():
                output.append(KnowledgeSearchResult("component", item["id"], item["title"], item["status"], item))
        return _results(output)


class DependencyQuery:
    def __init__(self, loader: KnowledgeIndexLoader) -> None:
        self.loader = loader

    def find(self, term: str) -> list[KnowledgeSearchResult]:
        text = (self.loader.root / "dependency_map.md").read_text(encoding="utf-8")
        if term.casefold() not in text.casefold():
            return []
        return [KnowledgeSearchResult("dependency", term, term, "DOCUMENTED", {"source": "dependency_map.md"})]


class TraceabilityQuery:
    def __init__(self, loader: KnowledgeIndexLoader) -> None:
        self.loader = loader

    def for_requirement(self, identifier: str) -> list[KnowledgeSearchResult]:
        rows = [row for row in self.loader.traceability() if row["requirement_id"] == identifier]
        if not rows:
            raise KnowledgeIndexError(f"traceability not found: {identifier}")
        return _results(KnowledgeSearchResult("traceability", identifier, row["requirement"], row["status"], row) for row in rows)

    def search(self, term: str) -> list[KnowledgeSearchResult]:
        needle = term.casefold()
        rows = [row for row in self.loader.traceability() if needle in json.dumps(row).casefold()]
        return _results(KnowledgeSearchResult("traceability", row["requirement_id"], row["requirement"], row["status"], row) for row in rows)
