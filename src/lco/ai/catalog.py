"""Versioned controlled vocabulary for AI action plans."""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any


@dataclass(frozen=True)
class ActionSchemaDescriptor:
    name: str
    version: str
    parameters: tuple[str, ...]
    risk: str
    example: dict[str, Any]


class ActionCapabilityCatalog:
    version = "lco.actions.v1"

    def __init__(self) -> None:
        self.actions = {
            "create_folder": ActionSchemaDescriptor("create_folder", "1", ("path",), "MEDIUM", {"path": "<allowed-root>/new-folder"}),
            "open_data_folder": ActionSchemaDescriptor("open_data_folder", "1", ("path",), "LOW", {"path": "<allowed-root>/data"}),
            "run_diagnostics": ActionSchemaDescriptor("run_diagnostics", "1", (), "LOW", {}),
            "show_status": ActionSchemaDescriptor("show_status", "1", (), "LOW", {}),
            "export_report": ActionSchemaDescriptor("export_report", "1", (), "MEDIUM", {}),
        }
        self.aliases = {"get_status": "show_status", "diagnose": "run_diagnostics", "make_folder": "create_folder"}

    def resolve(self, name: str) -> tuple[str, str | None]:
        if name in self.actions:
            return name, None
        if name in self.aliases:
            return self.aliases[name], name
        return name, None

    def descriptor(self, name: str) -> ActionSchemaDescriptor:
        canonical, _ = self.resolve(name)
        if canonical not in self.actions:
            raise ValueError(f"unknown action: {name}")
        return self.actions[canonical]

    def as_dict(self) -> dict[str, Any]:
        return {"version": self.version, "actions": {name: asdict(desc) for name, desc in self.actions.items()}, "aliases": dict(self.aliases)}


class ActionAliasResolver:
    def __init__(self, catalog: ActionCapabilityCatalog | None = None) -> None:
        self.catalog = catalog or ActionCapabilityCatalog()

    def resolve(self, name: str) -> str:
        canonical, _ = self.catalog.resolve(name)
        if canonical not in self.catalog.actions:
            raise ValueError(f"blocked action: {name}")
        return canonical


class ActionPromptBuilder:
    def __init__(self, catalog: ActionCapabilityCatalog | None = None) -> None:
        self.catalog = catalog or ActionCapabilityCatalog()

    def build(self, objective: str, context: str = "") -> str:
        lines = [f"{name}: parameters={list(descriptor.parameters)}" for name, descriptor in self.catalog.actions.items()]
        example = '{"steps":[{"action":"show_status","parameters":{},"reason":"inspect status","citations":["<evidence_id>"]}]}'
        return ("ONLY JSON. NO markdown. Use exactly one of these actions: " + ", ".join(self.catalog.actions) +
                ". Required schema: steps list; each step has action, parameters, reason, citations.\n" +
                "\n".join(lines) + "\nExample valid JSON: " + example +
                f"\nObjective: {objective}\nEvidence (cite IDs only): {context[:1200]}")
