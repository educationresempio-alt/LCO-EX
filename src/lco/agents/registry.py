"""Persistent, manifest-driven registry for LCO agents and applications.

The registry deliberately stores metadata only.  It never imports or executes
an external agent during discovery; start/test actions remain explicit runtime
operations governed by the owning component.
"""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Iterable, cast


class AgentRegistryError(ValueError):
    """Invalid or unsafe agent manifest."""


@dataclass
class AgentRecord:
    agent_id: str
    name: str
    company: str = ""
    description: str = ""
    version: str = "1.0.0"
    status: str = "DISCOVERED"
    category: str = "assistant"
    capabilities: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    preferred_model: str = ""
    fallback_model: str = ""
    instructions: str = ""
    enabled: bool = True
    workspace: str = ""
    entry_point: str = ""
    runtime_type: str = "external_managed"
    selenium_enabled: bool = False
    selenium_runtime: str = ""
    browser_mode: str = ""
    ports: list[int] = field(default_factory=list)
    coding_provider: str = ""
    coding_model: str = ""
    test_mode: bool = True
    real_mode: bool = False
    dependencies: list[str] = field(default_factory=list)
    config_path: str = ""
    logs_path: str = ""
    backups_path: str = ""
    manifest_path: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    last_start: str = ""
    last_test: str = ""
    last_test_result: str = ""

    def validate(self) -> "AgentRecord":
        if not self.agent_id or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for char in self.agent_id):
            raise AgentRegistryError("agent_id must be a lowercase stable identifier")
        if not self.name.strip():
            raise AgentRegistryError("agent name is required")
        if self.runtime_type not in {"managed", "external_managed", "automation", "assistant"}:
            raise AgentRegistryError("unsupported runtime_type")
        if not self.category.strip():
            raise AgentRegistryError("agent category is required")
        for port in self.ports:
            if not 1 <= int(port) <= 65535:
                raise AgentRegistryError("invalid port")
        return self

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class AgentRegistry:
    """Atomic JSON registry with read-only manifest discovery."""

    def __init__(self, path: Path, discovery_roots: Iterable[Path] = ()) -> None:
        self.path = path.expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.discovery_roots = tuple(Path(item).expanduser().resolve() for item in discovery_roots)

    def list(self) -> tuple[AgentRecord, ...]:
        if not self.path.is_file():
            return ()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            items = raw.get("agents", []) if isinstance(raw, dict) else []
            return tuple(AgentRecord(**item).validate() for item in items if isinstance(item, dict))
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise AgentRegistryError(f"unable to load registry: {self.path}") from exc

    def get(self, agent_id: str) -> AgentRecord | None:
        return next((item for item in self.list() if item.agent_id == agent_id), None)

    def save(self, record: AgentRecord) -> AgentRecord:
        record.validate()
        current = {item.agent_id: item for item in self.list()}
        record.updated_at = datetime.now(UTC).isoformat()
        current[record.agent_id] = record
        payload = {"schema": "lco.agent-registry.v1", "agents": [item.as_dict() for item in sorted(current.values(), key=lambda item: item.agent_id)]}
        fd, temporary = tempfile.mkstemp(prefix="registry-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
            Path(temporary).replace(self.path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return record

    def discover(self) -> tuple[AgentRecord, ...]:
        discovered: list[AgentRecord] = []
        for root in self.discovery_roots:
            if not root.is_dir():
                continue
            for manifest_path in sorted(root.rglob("manifest.json")):
                try:
                    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
                    payload = raw.get("manifest", raw) if isinstance(raw, dict) else {}
                    if not isinstance(payload, dict):
                        continue
                    record = AgentRecord(
                        agent_id=str(payload.get("agent_id") or manifest_path.parent.name),
                        name=str(payload.get("name") or manifest_path.parent.name),
                        company=str(payload.get("company", "")),
                        description=str(payload.get("description", payload.get("objective", ""))),
                        version=str(payload.get("version", "1.0.0")),
                        status=str(payload.get("status", "DISCOVERED")),
                        category=str(payload.get("category", "assistant")),
                        capabilities=[str(item) for item in payload.get("capabilities", []) if isinstance(item, (str, int))],
                        tools=[str(item) for item in payload.get("tools", []) if isinstance(item, (str, int))],
                        preferred_model=str(payload.get("preferred_model", payload.get("coding_model", ""))),
                        fallback_model=str(payload.get("fallback_model", "")),
                        instructions=str(payload.get("instructions", "")),
                        enabled=bool(payload.get("enabled", True)),
                        workspace=str(payload.get("workspace", manifest_path.parent)),
                        entry_point=str(payload.get("entry_point", "")),
                        runtime_type=str(payload.get("runtime_type", "managed")),
                        selenium_enabled=bool(payload.get("selenium_enabled", False)),
                        selenium_runtime=str(payload.get("selenium_runtime", "")),
                        browser_mode=str(payload.get("browser_mode", "")),
                        ports=[int(item) for item in payload.get("ports", []) if isinstance(item, (int, str)) and str(item).isdigit()],
                        coding_provider=str(payload.get("coding_provider", "")),
                        coding_model=str(payload.get("coding_model", "")),
                        test_mode=bool(payload.get("test_mode", True)),
                        real_mode=bool(payload.get("real_mode", False)),
                        dependencies=[str(item) for item in payload.get("dependencies", []) if isinstance(item, (str, int))],
                        manifest_path=str(manifest_path),
                        config_path=str(payload.get("config_path", "")),
                        logs_path=str(payload.get("logs_path", "")),
                        backups_path=str(payload.get("backups_path", "")),
                    ).validate()
                except (OSError, json.JSONDecodeError, TypeError, ValueError, AgentRegistryError):
                    continue
                discovered.append(self.save(record))
        return tuple(discovered)

    def register_external(self, *, agent_id: str, name: str, path: Path, **metadata: object) -> AgentRecord:
        """Register metadata for an external agent without touching its files."""
        record = AgentRecord(agent_id=agent_id, name=name, workspace=str(path.resolve()), runtime_type="external_managed")
        for key in ("company", "description", "version", "status", "category", "entry_point", "selenium_runtime", "browser_mode", "coding_provider", "coding_model", "preferred_model", "fallback_model", "instructions", "config_path", "logs_path", "backups_path"):
            if key in metadata and isinstance(metadata[key], str):
                setattr(record, key, metadata[key])
        for key in ("capabilities", "tools"):
            value = metadata.get(key)
            if isinstance(value, (list, tuple)):
                setattr(record, key, [str(item) for item in cast(Iterable[object], value)])
        if isinstance(metadata.get("enabled"), bool):
            record.enabled = bool(metadata["enabled"])
        if isinstance(metadata.get("selenium_enabled"), bool):
            record.selenium_enabled = bool(metadata.get("selenium_enabled"))
        if isinstance(metadata.get("test_mode"), bool):
            record.test_mode = bool(metadata.get("test_mode"))
        if isinstance(metadata.get("real_mode"), bool):
            record.real_mode = bool(metadata.get("real_mode"))
        return self.save(record)
