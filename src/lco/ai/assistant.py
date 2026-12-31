"""Knowledge-grounded assistant with a deterministic offline fallback."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from lco.knowledge import KnowledgeIndexLoader, TraceabilityQuery

from .provider import ProviderUnavailableError


class _TextProvider(Protocol):
    def generate(self, prompt: str) -> str: ...


@dataclass(frozen=True)
class AssistantAnswer:
    answer: str
    citations: tuple[str, ...]
    provider: str
    fallback: bool

    def as_dict(self) -> dict[str, object]:
        return {"answer": self.answer, "citations": list(self.citations), "provider": self.provider, "fallback": self.fallback}


class KnowledgeAssistant:
    def __init__(self, loader: KnowledgeIndexLoader, provider: _TextProvider | None = None) -> None:
        self.loader = loader
        self.provider = provider

    def ask(self, question: str) -> AssistantAnswer:
        if not question.strip():
            raise ValueError("question must not be empty")
        results = TraceabilityQuery(self.loader).search(question)
        if not results:
            merged = {}
            for term in question.split():
                if len(term) >= 4:
                    for item in TraceabilityQuery(self.loader).search(term):
                        merged[item.identifier] = item
            results = list(merged.values())
        selected = results[:5]
        source_by_item = [str(item.details.get("file", item.details.get("source", "knowledge_index.json"))) for item in selected]
        citations = tuple(sorted(set(source_by_item)))
        context = "\n".join(f"- {item.title} [{item.status}] ({item.identifier}) source={source}" for item, source in zip(selected, source_by_item))
        prompt = f"Answer using only this local KB context. Cite source paths.\nQuestion: {question}\nContext:\n{context[:6000]}"
        if self.provider is not None:
            try:
                return AssistantAnswer(self.provider.generate(prompt), citations, "ollama", False)
            except ProviderUnavailableError:
                pass
        answer = "No local model response available. Relevant KB entries: " + (", ".join(item.title for item in selected) or "none")
        return AssistantAnswer(answer, citations, "local-kb", True)
