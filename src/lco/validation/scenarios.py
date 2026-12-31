from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ValidationScenario:
    scenario_id: str
    title: str
    category: str
    acceptance: tuple[str, ...]


DEFAULT_SCENARIOS = tuple(
    ValidationScenario(
        item, item.replace("-", " ").title(), category, ("no unhandled exception",)
    )
    for item, category in (
        ("runtime-lifecycle", "runtime"),
        ("persistence-integrity", "persistence"),
        ("backlog-classification", "backlog"),
        ("codex-bridge", "codex"),
        ("qwen-fallback", "provider"),
        ("governance-invariants", "governance"),
        ("economy-ledger", "economy"),
        ("gui-controller", "gui"),
        ("installation-release", "release"),
        ("performance-controlled", "performance"),
    )
)


def available_scenarios(root: Path) -> tuple[ValidationScenario, ...]:
    return DEFAULT_SCENARIOS if root.exists() else ()
