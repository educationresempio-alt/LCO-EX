"""Prompt validation, hashing and duplicate prevention."""
from __future__ import annotations

from pathlib import Path

from .models import SupervisorDecision, hash_file


class PromptDiscoveryError(ValueError):
    """A next prompt cannot be used safely."""


class PromptDiscovery:
    def __init__(self, allowed_roots: tuple[str | Path, ...] = ()) -> None:
        self.allowed_roots = tuple(Path(root).expanduser().resolve() for root in allowed_roots)

    def _allowed(self, path: Path) -> bool:
        if not self.allowed_roots:
            return True
        return any(path == root or root in path.parents for root in self.allowed_roots)

    def resolve(self, decision: SupervisorDecision, current_prompt: str | Path) -> tuple[Path, str]:
        if not decision.prompt_file:
            raise PromptDiscoveryError("decision senza prompt_file")
        candidate = Path(decision.prompt_file).expanduser()
        if not candidate.is_absolute():
            candidate = Path(current_prompt).resolve().parent / candidate
        candidate = candidate.resolve()
        if not self._allowed(candidate):
            raise PromptDiscoveryError(f"prompt fuori dai root autorizzati: {candidate}")
        if not candidate.is_file() or candidate.suffix.casefold() not in {".txt", ".md"}:
            raise PromptDiscoveryError(f"next prompt non trovato o non testuale: {candidate}")
        return candidate, hash_file(candidate)

    @staticmethod
    def duplicate(prompt_hash: str, completed_hashes: tuple[str, ...]) -> bool:
        return bool(prompt_hash) and prompt_hash in completed_hashes
