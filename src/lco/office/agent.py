"""Persistent LCO Office Agent manifest and safe capability module."""
from __future__ import annotations

import json
from pathlib import Path

from lco.agents.registry import AgentRecord, AgentRegistry

from .models import OfficeAgentManifest


def ensure_office_agent(root: str | Path, workspace: str | Path, registry: AgentRegistry | None = None, *, preferred_model: str = "qwen3-coder:30b", fallback_models: tuple[str, ...] = ("qwen3.6:35b-a3b", "gemma3:12b")) -> AgentRecord:
    state_root, work_root = Path(root).expanduser().resolve(), Path(workspace).expanduser().resolve()
    state_root.mkdir(parents=True, exist_ok=True)
    work_root.mkdir(parents=True, exist_ok=True)
    registry = registry or AgentRegistry(state_root / "registry.json", (state_root,))
    manifest = OfficeAgentManifest(preferred_model=preferred_model, fallback_models=fallback_models).validate()
    agent_dir = state_root / manifest.agent_id
    agent_dir.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "lco.office-agent.v1", "manifest": {**manifest.as_dict(), "workspace": str(work_root), "manifest_path": str(agent_dir / "manifest.json")}}
    (agent_dir / "manifest.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    record = AgentRecord(manifest.agent_id, manifest.name, description=manifest.description, version=manifest.version, status="ACTIVE", category=manifest.category, capabilities=list(manifest.capabilities), tools=list(manifest.tools), preferred_model=manifest.preferred_model, fallback_model=manifest.fallback_models[0], instructions="Parti in VERIFY/PREPARE. REAL è sempre human-gated; SURF non operativo.", workspace=str(work_root), runtime_type="assistant", test_mode=True, real_mode=False, manifest_path=str(agent_dir / "manifest.json"), config_path=str(agent_dir / "manifest.json"), logs_path=str(state_root / "office-audit"), backups_path=str(state_root / "office-backups"))
    return registry.save(record)


__all__ = ["ensure_office_agent"]
