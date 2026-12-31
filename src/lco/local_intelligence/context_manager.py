"""Deterministic hybrid context selection with source-evidence recovery."""
from __future__ import annotations

import ast
import json
import math
import os
import re
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from typing import Iterable

from .parallel import GovernedParallelExecutor


_TOKEN = re.compile(r"[A-Za-zÀ-ÿ_][A-Za-zÀ-ÿ0-9_-]{1,}")
_SKIP = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "build",
    "dist",
    ".venv",
    "venv",
    "node_modules",
    ".lco-state",
    ".state",
    "artifacts",
}


def _tokens(value: str) -> set[str]:
    values: set[str] = set()
    for item in _TOKEN.findall(value):
        lowered = item.casefold()
        values.add(lowered)
        values.update(
            part for part in re.split(r"[_-]+", lowered) if len(part) > 1
        )
    return values


@dataclass(frozen=True)
class ContextChunk:
    chunk_id: str
    path: str
    start_line: int
    end_line: int
    kind: str
    symbols: tuple[str, ...]
    digest: str
    excerpt: str


@dataclass(frozen=True)
class ContextEvidence:
    chunk: ContextChunk
    score: float
    matched_terms: tuple[str, ...]
    original_verified: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "chunk": asdict(self.chunk),
            "score": round(self.score, 4),
            "matched_terms": list(self.matched_terms),
            "original_verified": self.original_verified,
        }


@dataclass(frozen=True)
class WorkingSet:
    objective: str
    evidence: tuple[ContextEvidence, ...]
    total_characters: int
    truncated: bool
    index_fingerprint: str

    def as_dict(self) -> dict[str, object]:
        return {
            "objective": self.objective,
            "evidence": [item.as_dict() for item in self.evidence],
            "total_characters": self.total_characters,
            "truncated": self.truncated,
            "index_fingerprint": self.index_fingerprint,
        }


class ActiveResourceContext:
    """Repository map plus lexical/structural semantic ranking.

    This is deliberately local and deterministic: semantics are derived from
    identifiers, symbols, paths and neighboring terms, with no external RAG.
    """

    def __init__(
        self,
        root: Path,
        cache_path: Path | None = None,
        *,
        max_file_bytes: int = 512_000,
        max_workers: int = 4,
    ) -> None:
        self.root = root.resolve()
        self.cache_path = cache_path or self.root / ".lco-state/local-intelligence/context-index.json"
        self.max_file_bytes = max_file_bytes
        self.max_workers = max_workers
        self._chunks: list[ContextChunk] = []

    def build(self) -> tuple[ContextChunk, ...]:
        current = self._source_manifest()
        cached = self._load_cache()
        if cached and cached.get("manifest") == current:
            raw_chunks = cached.get("chunks", ())
            if not isinstance(raw_chunks, (list, tuple)):
                raw_chunks = ()
            self._chunks = [
                ContextChunk(
                    **{
                        **item,
                        "symbols": tuple(item.get("symbols", ())),
                    }
                )
                for item in raw_chunks
                if isinstance(item, dict)
            ]
            return tuple(self._chunks)
        chunks: list[ContextChunk] = []

        def read_and_chunk(relative: str) -> list[ContextChunk]:
            path = self.root / relative
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return []
            return self._chunk_file(relative, content)

        results = GovernedParallelExecutor(self.max_workers).map_independent(
            current, read_and_chunk
        )
        for result in results:
            if result.value:
                chunks.extend(result.value)
        self._chunks = chunks
        payload = {
            "schema_version": "lco.context-index.v1",
            "manifest": current,
            "chunks": [asdict(item) for item in chunks],
        }
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.cache_path)
        return tuple(chunks)

    def select(
        self,
        objective: str,
        *,
        max_records: int = 12,
        max_characters: int = 18_000,
        required_paths: Iterable[str] = (),
    ) -> WorkingSet:
        if not self._chunks:
            self.build()
        query = _tokens(objective)
        required = {str(Path(path)).replace("\\", "/") for path in required_paths}
        scored: list[ContextEvidence] = []
        for chunk in self._chunks:
            haystack = _tokens(
                f"{chunk.path} {' '.join(chunk.symbols)} {chunk.excerpt}"
            )
            overlap = query & haystack
            union = query | haystack
            lexical = len(overlap) / max(1, len(query))
            semantic = len(overlap) / max(1, len(union))
            symbol_bonus = 0.15 if query & {item.casefold() for item in chunk.symbols} else 0
            path_bonus = 0.25 if chunk.path in required else 0
            score = lexical * 0.55 + math.sqrt(semantic) * 0.2 + symbol_bonus + path_bonus
            if score > 0 or chunk.path in required:
                scored.append(
                    ContextEvidence(
                        chunk,
                        score,
                        tuple(sorted(overlap)),
                        self._verify_original(chunk),
                    )
                )
        scored.sort(key=lambda item: (-item.score, item.chunk.path, item.chunk.start_line))
        selected: list[ContextEvidence] = []
        characters = 0
        seen_digests: set[str] = set()
        truncated = False
        for item in scored:
            if item.chunk.digest in seen_digests:
                continue
            next_size = len(item.chunk.excerpt)
            if len(selected) >= max_records or characters + next_size > max_characters:
                truncated = True
                continue
            selected.append(item)
            seen_digests.add(item.chunk.digest)
            characters += next_size
        fingerprint = sha256(
            "|".join(item.chunk.digest for item in selected).encode("utf-8")
        ).hexdigest()
        return WorkingSet(
            objective,
            tuple(selected),
            characters,
            truncated,
            fingerprint,
        )

    def recover_original(self, evidence: ContextEvidence) -> str:
        path = (self.root / evidence.chunk.path).resolve()
        if self.root not in path.parents and path != self.root:
            raise ValueError("evidence path escaped repository")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(
            lines[evidence.chunk.start_line - 1 : evidence.chunk.end_line]
        )

    def _source_manifest(self) -> dict[str, str]:
        manifest: dict[str, str] = {}
        extensions = {
            ".py",
            ".md",
            ".txt",
            ".json",
            ".csv",
            ".toml",
            ".yaml",
            ".yml",
            ".ps1",
        }
        for path in sorted(self.root.rglob("*")):
            if not path.is_file() or path.suffix.casefold() not in extensions:
                continue
            relative = path.relative_to(self.root)
            if any(part in _SKIP or part.startswith(".agent-") for part in relative.parts):
                continue
            try:
                if path.stat().st_size > self.max_file_bytes:
                    continue
                digest = sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            manifest[relative.as_posix()] = digest
        return manifest

    def _chunk_file(self, relative: str, content: str) -> list[ContextChunk]:
        lines = content.splitlines()
        symbols: dict[int, str] = {}
        if relative.endswith(".py"):
            try:
                tree = ast.parse(content)
                for node in ast.walk(tree):
                    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                        symbols[node.lineno] = node.name
            except SyntaxError:
                pass
        chunks: list[ContextChunk] = []
        chunk_size = 80 if relative.endswith(".py") else 50
        for start in range(0, len(lines) or 1, chunk_size):
            end = min(len(lines), start + chunk_size)
            excerpt = "\n".join(lines[start:end])
            if not excerpt.strip():
                continue
            chunk_symbols = tuple(
                value for line, value in symbols.items() if start < line <= end
            )
            digest = sha256(excerpt.encode("utf-8")).hexdigest()
            chunks.append(
                ContextChunk(
                    f"{relative}:{start + 1}:{digest[:12]}",
                    relative,
                    start + 1,
                    end,
                    "code" if relative.endswith(".py") else "document",
                    chunk_symbols,
                    digest,
                    excerpt,
                )
            )
        return chunks

    def _verify_original(self, chunk: ContextChunk) -> bool:
        try:
            original = self.recover_original(
                ContextEvidence(chunk, 0.0, (), False)
            )
        except (OSError, ValueError):
            return False
        return sha256(original.encode("utf-8")).hexdigest() == chunk.digest

    def _load_cache(self) -> dict[str, object] | None:
        try:
            value = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None
