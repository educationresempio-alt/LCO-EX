"""Minimal, cited context selection for structured plan generation."""
from __future__ import annotations

import json
import time
from dataclasses import dataclass

from lco.knowledge import KnowledgeIndexLoader, KnowledgeSearchResult, TraceabilityQuery

from .policy import ActionPolicy


@dataclass(frozen=True)
class MissingEvidenceReport:
    objective: str
    missing_terms: tuple[str, ...]
    attempts: int
    sufficient: bool


@dataclass(frozen=True)
class QueryExpansionPolicy:
    max_attempts: int = 1
    max_terms: int = 6
    vocabulary: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("status", ("CoreEngine", "Execution")),
        ("diagnostics", ("Verification", "Dependency")),
        ("scheduler", ("Execution", "Planning")),
        ("recovery", ("Persistence", "Execution")),
        ("monitoring", ("Observability", "Execution")),
        ("report", ("Finalization", "Verification")),
    )


class ContextSufficiencyCheck:
    def __init__(self, minimum_records: int = 1) -> None:
        self.minimum_records = minimum_records

    def evaluate(self, trace: "PlanGenerationTrace") -> bool:
        return trace.selected_count >= self.minimum_records and bool(trace.evidence)


@dataclass(frozen=True)
class ContextEvidence:
    evidence_id: str
    title: str
    source: str
    excerpt: str


@dataclass(frozen=True)
class ProjectStateSnapshot:
    version: str
    tests: str
    baseline: str
    policy: dict[str, str]


@dataclass(frozen=True)
class ContextSelectionPolicy:
    max_records: int = 5
    max_chars: int = 4000


@dataclass(frozen=True)
class PlanGenerationTrace:
    objective: str
    evidence: tuple[ContextEvidence, ...]
    selected_count: int
    truncated: bool
    sufficient: bool
    initial_count: int = 0
    additional_count: int = 0
    expansion_attempts: int = 0
    cache_hits: int = 0
    expansion_hits: int = 0
    selection_ms: float = 0.0

    @property
    def citations(self) -> tuple[str, ...]:
        return tuple(sorted({item.source for item in self.evidence}))


class PlanContextBuilder:
    def __init__(self, loader: KnowledgeIndexLoader, policy: ContextSelectionPolicy | None = None, action_policy: ActionPolicy | None = None) -> None:
        self.loader = loader
        self.policy = policy or ContextSelectionPolicy()
        self.action_policy = action_policy or ActionPolicy()
        self._query_cache: dict[str, tuple[object, ...]] = {}
        self.metrics: dict[str, int | float] = {"cache_hits": 0, "expansion_hits": 0, "selection_ms": 0.0}

    def _search(self, term: str):
        key = term.casefold().strip()
        if key in self._query_cache:
            self.metrics["cache_hits"] += 1
            return list(self._query_cache[key])
        raw = TraceabilityQuery(self.loader).search(term)
        results = tuple(item for item in raw if term.casefold() in " ".join(
            str(item.details.get(key, "")) for key in ("requirement", "component", "file", "test")
        ).casefold() or term.casefold() in (item.title + item.identifier).casefold())
        self._query_cache[key] = results
        return list(results)

    def snapshot(self) -> ProjectStateSnapshot:
        payload = self.loader.load()
        baseline = payload.get("baseline", {})
        return ProjectStateSnapshot(str(payload.get("generated_for", "unknown")), "controlled baseline", str(baseline.get("tag", "unknown")), {name: level.value for name, level in self.action_policy.rules.items()})

    def build(self, objective: str) -> PlanGenerationTrace:
        if not objective.strip():
            raise ValueError("objective must not be empty")
        started = time.perf_counter()
        results = self._search(objective)
        if not results:
            for term in objective.split():
                if len(term) >= 4:
                    results.extend(self._search(term))
        if not results:
            # Keep planning deterministic when the exact objective has no trace row:
            # use the first indexed requirements as bounded, cited baseline evidence.
            results = [
                KnowledgeSearchResult("requirement", item["id"], item["title"], item["status"], item)
                for item in self.loader.load().get("requirements", [])[: self.policy.max_records]
            ]
        results = self._rank(objective, results)
        evidence: list[ContextEvidence] = []
        used = 0
        truncated = False
        for item in results:
            source = str(item.details.get("file", item.details.get("source", "knowledge_index.json")))
            excerpt = json.dumps({"id": item.identifier, "title": item.title, "status": item.status}, sort_keys=True)
            if len(evidence) >= self.policy.max_records or used + len(excerpt) > self.policy.max_chars:
                truncated = True
                break
            evidence.append(ContextEvidence(item.identifier, item.title, source, excerpt))
            used += len(excerpt)
        self.metrics["selection_ms"] += (time.perf_counter() - started) * 1000
        return PlanGenerationTrace(objective, tuple(evidence), len(evidence), truncated, bool(evidence), selection_ms=round((time.perf_counter() - started) * 1000, 3), cache_hits=int(self.metrics["cache_hits"]))

    @staticmethod
    def _rank(objective: str, results):
        terms = tuple(part.casefold() for part in objective.split())
        unique = {item.identifier: item for item in results}
        return sorted(unique.values(), key=lambda item: (-sum(term in (item.title + item.identifier).casefold() for term in terms), item.identifier))

    def build_with_expansion(self, objective: str, policy: QueryExpansionPolicy | None = None) -> tuple[PlanGenerationTrace, MissingEvidenceReport]:
        """Perform one deterministic local query expansion, never a provider call."""
        expansion = policy or QueryExpansionPolicy()
        initial = self.build(objective)
        if ContextSufficiencyCheck().evaluate(initial) or expansion.max_attempts < 1:
            return PlanGenerationTrace(initial.objective, initial.evidence, initial.selected_count, initial.truncated, initial.sufficient, initial.selected_count, 0, 0), MissingEvidenceReport(objective, (), 0, initial.sufficient)
        terms_list = [part.casefold() for part in objective.split() if len(part) >= 4]
        vocabulary = dict(expansion.vocabulary)
        for part in tuple(terms_list):
            terms_list.extend(vocabulary.get(part, ()))
        terms = tuple(dict.fromkeys(terms_list))[:expansion.max_terms]
        results = []
        for term in terms:
            results.extend(self._search(term))
        known = {item.evidence_id for item in initial.evidence}
        evidence = list(initial.evidence)
        used = sum(len(item.excerpt) for item in evidence)
        for item in results:
            if item.identifier in known:
                continue
            excerpt = json.dumps({"id": item.identifier, "title": item.title, "status": item.status}, sort_keys=True)
            if len(evidence) >= self.policy.max_records or used + len(excerpt) > self.policy.max_chars:
                break
            evidence.append(ContextEvidence(item.identifier, item.title, str(item.details.get("file", "knowledge_index.json")), excerpt))
            known.add(item.identifier)
            used += len(excerpt)
        additional = len(evidence) - len(initial.evidence)
        expansion_hits = int(additional > 0)
        self.metrics["expansion_hits"] += expansion_hits
        trace = PlanGenerationTrace(objective, tuple(evidence), len(evidence), initial.truncated, bool(evidence), len(initial.evidence), additional, 1, int(self.metrics["cache_hits"]), expansion_hits, initial.selection_ms)
        missing = tuple(term for term in terms if not any(term in item.title.casefold() or term in item.excerpt.casefold() for item in evidence))
        return trace, MissingEvidenceReport(objective, missing, 1, ContextSufficiencyCheck().evaluate(trace))
