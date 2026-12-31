from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.agents import AgentBuildError, AgentBuilder, AgentStatus


class Provider:
    def __init__(self, payload: str) -> None:
        self.payload = payload

    def generate_structured(self, prompt: str) -> str:
        return self.payload


def test_agent_builder_analyzes_approves_builds_and_tests(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path, Provider('{"steps":[{"step_id":"1","action":"show_status","parameters":{}}]}'))
    analysis = builder.analyze("Demo IFEP", "mostra lo stato", folders=(str(tmp_path),))
    assert analysis.valid and analysis.manifest is not None
    builder.approve(analysis.manifest)
    path = builder.build(analysis.manifest)
    assert (path / "manifest.json").is_file()
    assert builder.test(analysis.manifest.agent_id).status is AgentStatus.TESTED


def test_agent_builder_rejects_unknown_action_and_browser_without_allowlist(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path, Provider('{"steps":[{"action":"shell","parameters":{}}]}'))
    assert not builder.analyze("Unsafe", "esegui shell").valid
    analysis = builder.analyze("Browser", "leggi un sito", mode="browser")
    assert not analysis.valid


def test_agent_enable_requires_test_and_manifest_is_versioned(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path)
    analysis = builder.analyze("Status", "mostra stato")
    assert analysis.manifest is not None
    with pytest.raises(AgentBuildError):
        builder.set_status(analysis.manifest.agent_id, AgentStatus.ENABLED)
    builder.approve(analysis.manifest)
    builder.build(analysis.manifest)
    enabled = builder.set_status(analysis.manifest.agent_id, AgentStatus.ENABLED)
    raw = json.loads((tmp_path / "agents" / enabled.agent_id / "manifest.json").read_text())
    assert raw["schema"] == "lco.agent.v1" and raw["manifest"]["status"] == "ENABLED"


def test_enabled_agent_runs_only_after_explicit_consent(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path)
    analysis = builder.analyze("Status helper", "show project status")
    assert analysis.valid and analysis.manifest
    builder.approve(analysis.manifest)
    builder.build(analysis.manifest)
    builder.set_status(analysis.manifest.agent_id, AgentStatus.ENABLED)
    with pytest.raises(AgentBuildError):
        builder.run(analysis.manifest.agent_id)
    result = builder.run(analysis.manifest.agent_id, consent=True)
    assert result.success and result.status == "COMPLETED"


def test_agent_version_history_supports_governed_rollback(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path)
    analysis = builder.analyze("Rollback helper", "show status")
    assert analysis.manifest
    builder.approve(analysis.manifest)
    builder.build(analysis.manifest)
    updated = builder.catalog.load(analysis.manifest.agent_id)
    updated.version = "1.1.0"
    builder.catalog.save(updated)
    restored = builder.catalog.rollback(analysis.manifest.agent_id)
    assert restored.version == "1.0.0"
    assert restored.status is AgentStatus.DISABLED


def test_rollback_skips_duplicate_snapshots_of_active_version(tmp_path: Path) -> None:
    builder = AgentBuilder(tmp_path / "agents", tmp_path)
    analysis = builder.analyze("Repeated rollback", "show status")
    assert analysis.manifest
    builder.approve(analysis.manifest)
    builder.build(analysis.manifest)
    current = builder.catalog.load(analysis.manifest.agent_id)
    current.version = "1.1.0"
    builder.catalog.save(current)
    builder.catalog.save(current)
    restored = builder.catalog.rollback(analysis.manifest.agent_id)
    assert restored.version == "1.0.0"
