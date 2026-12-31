"""Small governed factory facade over the existing AgentBuilder."""
from __future__ import annotations

from pathlib import Path

from .builder import AgentBuilder, AgentBuildError, AgentManifest, _StructuredProvider
from .registry import AgentRecord, AgentRegistry


class AgentFactory:
    """Create validated agent manifests and register them atomically."""

    def __init__(self, root: Path, workspace: Path, registry: AgentRegistry | None = None, provider: _StructuredProvider | None = None) -> None:
        self.root = root.resolve()
        self.builder = AgentBuilder(self.root, workspace.resolve(), provider=provider)
        self.registry = registry or AgentRegistry(self.root / "registry.json", (self.root,))

    def create(
        self,
        name: str,
        objective: str,
        *,
        mode: str = "local",
        domains: tuple[str, ...] = (),
        folders: tuple[str, ...] = (),
        max_steps: int = 3,
        confirmations: tuple[str, ...] = (),
        actions: tuple[str, ...] = (),
        category: str = "assistant",
        capabilities: tuple[str, ...] = (),
        tools: tuple[str, ...] = (),
        preferred_model: str = "",
        fallback_model: str = "",
        instructions: str = "",
    ) -> AgentManifest:
        analysis = self.builder.analyze(
            name,
            objective,
            mode=mode,
            domains=domains,
            folders=folders,
            max_steps=max_steps,
            confirmations=confirmations,
            actions=actions,
        )
        if not analysis.valid or analysis.manifest is None:
            raise AgentBuildError(analysis.reason)
        manifest = self.builder.approve(analysis.manifest)
        self.builder.catalog.save(manifest)
        self.registry.save(AgentRecord(agent_id=manifest.agent_id, name=manifest.name, description=manifest.objective, version=manifest.version, status=manifest.status.value, category=category, capabilities=list(capabilities), tools=list(tools), preferred_model=preferred_model, fallback_model=fallback_model, instructions=instructions, workspace=str(self.builder.workspace), runtime_type="assistant", manifest_path=str(self.root / manifest.agent_id / "manifest.json")))
        return manifest
