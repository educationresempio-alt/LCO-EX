"""Versioned, deny-by-default local plugin management.

The implementation deliberately supports declarative capability bindings only.
It never imports an installed plugin entry point or lets a package bypass LCO
policy.  Non-native code can only be probed through the fixed LCO-owned
``SkillProcessSandbox`` health check until a separately reviewed runner exists.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterable, Protocol

from lco.openclaw.models import SkillRisk
from lco.openclaw.scanner import SkillSecurityScanner
from lco.openclaw.sandbox import SkillProcessSandbox
from .secure_runtime import (
    SecurePluginService,
    SecurePluginState,
    TrustLevel,
    create_worker_source_package,
    public_trust_key,
)
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


PLUGIN_API_VERSION = "lco.plugin.v1"
_ID = re.compile(r"^[a-z][a-z0-9-]{2,80}$")
_LICENSES = {"MIT", "Apache-2.0", "BSD-3-Clause", "GPL-3.0-or-later", "LCO-Official"}
_PERMISSIONS = {
    "filesystem_read",
    "filesystem_write",
    "filesystem_move",
    "filesystem_delete",
    "network_read",
    "network_write",
    "browser_read",
    "browser_interact",
    "browser_submit",
    "shell",
    "process_start",
    "process_kill",
    "clipboard_read",
    "clipboard_write",
    "notifications",
    "email_read",
    "email_send",
    "calendar_read",
    "calendar_write",
    "credentials",
    "camera",
    "microphone",
    "screen_capture",
    "system_info",
    "scheduler",
    "background_service",
}


class PluginError(ValueError):
    """A plugin package or lifecycle request is invalid under LCO policy."""


class PluginState(StrEnum):
    DISCOVERED = "DISCOVERED"
    QUARANTINED = "QUARANTINED"
    SCANNED = "SCANNED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    INSTALLED_DISABLED = "INSTALLED_DISABLED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    UPDATE_AVAILABLE = "UPDATE_AVAILABLE"
    BROKEN = "BROKEN"
    INCOMPATIBLE = "INCOMPATIBLE"
    REJECTED = "REJECTED"
    REMOVED = "REMOVED"


@dataclass(frozen=True)
class PermissionProfile:
    requested: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    allowed_paths: tuple[str, ...] = ()
    allowed_domains: tuple[str, ...] = ()
    timeout_seconds: float = 30.0
    rate_limit: int = 1
    max_output: int = 20_000
    consent_required: bool = True

    def validate(self) -> "PermissionProfile":
        unknown = sorted((set(self.requested) | set(self.optional)) - _PERMISSIONS)
        if unknown:
            raise PluginError(f"unknown plugin permission: {', '.join(unknown)}")
        if set(self.requested) & set(self.optional):
            raise PluginError("a permission cannot be both required and optional")
        if self.timeout_seconds <= 0 or self.rate_limit < 1 or self.max_output < 1:
            raise PluginError("invalid permission limits")
        return self

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {
            "requested": list(self.requested),
            "optional": list(self.optional),
            "allowed_paths": list(self.allowed_paths),
            "allowed_domains": list(self.allowed_domains),
        }


@dataclass(frozen=True)
class PluginManifest:
    plugin_id: str
    name: str
    version: str
    description: str
    author: str
    homepage: str
    source_repository: str
    license: str
    minimum_lco_version: str
    entry_point: str
    capabilities: tuple[str, ...]
    permissions: PermissionProfile
    dependencies: tuple[str, ...]
    risk_level: SkillRisk
    supported_platforms: tuple[str, ...]
    update_source: str
    checksum: str
    maximum_lco_version: str | None = None
    signature: str | None = None
    rollback_strategy: str = "restore-previous-package"
    category: str = "General"
    tags: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PluginManifest":
        required = {
            "plugin_id",
            "name",
            "version",
            "description",
            "author",
            "homepage",
            "source_repository",
            "license",
            "minimum_lco_version",
            "entry_point",
            "capabilities",
            "permissions",
            "dependencies",
            "risk_level",
            "supported_platforms",
            "update_source",
            "checksum",
            "rollback_strategy",
            "category",
            "tags",
        }
        missing = sorted(required - set(raw))
        if missing:
            raise PluginError(f"manifest missing required fields: {', '.join(missing)}")
        identifier = str(raw["plugin_id"])
        if not _ID.fullmatch(identifier):
            raise PluginError("plugin_id must be a stable lowercase identifier")
        license_name = str(raw["license"])
        if license_name not in _LICENSES:
            raise PluginError(f"unknown or unapproved license: {license_name}")
        values = (
            "name",
            "version",
            "description",
            "author",
            "homepage",
            "source_repository",
            "minimum_lco_version",
            "entry_point",
            "update_source",
            "checksum",
            "rollback_strategy",
            "category",
        )
        if any(not str(raw[key]).strip() for key in values):
            raise PluginError("manifest contains an empty mandatory value")
        for pathish in (
            str(raw["entry_point"]),
            *[str(item) for item in raw["dependencies"]],
        ):
            if ".." in Path(pathish).parts or pathish.startswith(("/", "\\")):
                raise PluginError("manifest contains a traversal or absolute path")
        permissions = raw["permissions"]
        if not isinstance(permissions, dict):
            raise PluginError("permissions must be an object")
        profile = PermissionProfile(
            requested=tuple(permissions.get("requested", ())),
            optional=tuple(permissions.get("optional", ())),
            allowed_paths=tuple(permissions.get("allowed_paths", ())),
            allowed_domains=tuple(permissions.get("allowed_domains", ())),
            timeout_seconds=float(permissions.get("timeout_seconds", 30)),
            rate_limit=int(permissions.get("rate_limit", 1)),
            max_output=int(permissions.get("max_output", 20_000)),
            consent_required=bool(permissions.get("consent_required", True)),
        ).validate()
        try:
            risk = SkillRisk(str(raw["risk_level"]))
        except ValueError as exc:
            raise PluginError("invalid risk_level") from exc
        if (
            not str(raw["checksum"]).startswith("sha256:")
            or len(str(raw["checksum"])) != 71
        ):
            raise PluginError("checksum must be a sha256 digest")
        capabilities = tuple(str(item) for item in raw["capabilities"])
        if not capabilities or len(set(capabilities)) != len(capabilities):
            raise PluginError("capabilities must be a non-empty unique list")
        return cls(
            identifier,
            str(raw["name"]),
            str(raw["version"]),
            str(raw["description"]),
            str(raw["author"]),
            str(raw["homepage"]),
            str(raw["source_repository"]),
            license_name,
            str(raw["minimum_lco_version"]),
            str(raw["entry_point"]),
            capabilities,
            profile,
            tuple(str(item) for item in raw["dependencies"]),
            risk,
            tuple(str(item) for item in raw["supported_platforms"]),
            str(raw["update_source"]),
            str(raw["checksum"]),
            str(raw.get("maximum_lco_version"))
            if raw.get("maximum_lco_version")
            else None,
            str(raw.get("signature")) if raw.get("signature") else None,
            str(raw["rollback_strategy"]),
            str(raw["category"]),
            tuple(str(item) for item in raw["tags"]),
        )

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["risk_level"] = self.risk_level.value
        payload["permissions"] = self.permissions.as_dict()
        for key in ("capabilities", "dependencies", "supported_platforms", "tags"):
            payload[key] = list(payload[key])
        return payload


@dataclass(frozen=True)
class PluginScanResult:
    risk: SkillRisk
    passed: bool
    findings: tuple[dict[str, Any], ...]
    sandbox_status: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "risk": self.risk.value,
            "passed": self.passed,
            "findings": list(self.findings),
            "sandbox_status": self.sandbox_status,
        }


@dataclass
class PluginRecord:
    manifest: PluginManifest
    state: PluginState
    source: str
    package_path: str
    installed_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    approved_permissions: tuple[str, ...] = ()
    reason: str = ""
    rollback_snapshot: str = ""
    tests: dict[str, Any] = field(default_factory=dict)
    local_changes: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "manifest": self.manifest.as_dict(),
            "state": self.state.value,
            "source": self.source,
            "package_path": self.package_path,
            "installed_at": self.installed_at,
            "checked_at": self.checked_at,
            "approved_permissions": list(self.approved_permissions),
            "reason": self.reason,
            "rollback_snapshot": self.rollback_snapshot,
            "tests": self.tests,
            "local_changes": self.local_changes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "PluginRecord":
        return cls(
            PluginManifest.from_dict(raw["manifest"]),
            PluginState(raw["state"]),
            str(raw["source"]),
            str(raw["package_path"]),
            str(raw.get("installed_at", "")),
            str(raw.get("checked_at", "")),
            tuple(raw.get("approved_permissions", ())),
            str(raw.get("reason", "")),
            str(raw.get("rollback_snapshot", "")),
            dict(raw.get("tests", {})),
            bool(raw.get("local_changes", False)),
        )


@dataclass(frozen=True)
class CapabilityBinding:
    capability_id: str
    provider: str
    executor: str
    plugin_id: str | None = None
    cost: float = 0.0
    latency_ms: int = 10
    risk: SkillRisk = SkillRisk.LOW
    privacy: str = "LOCAL"
    available: bool = True
    required_permissions: tuple[str, ...] = ()
    verification: str = "lco-core"
    reliability: float = 1.0
    provenance: str = "LCO core"
    priority: int = 10
    enabled: bool = True

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["risk"] = self.risk.value
        payload["required_permissions"] = list(self.required_permissions)
        return payload


class DynamicCapabilityRegistry:
    """Deterministic multi-binding selector; disabled plugins never bind."""

    def __init__(self) -> None:
        self._bindings: dict[str, list[CapabilityBinding]] = {}
        self._intent_ids: dict[str, str] = {}

    def register(self, binding: CapabilityBinding) -> None:
        items = self._bindings.setdefault(binding.capability_id, [])
        if any(
            item.provider == binding.provider and item.plugin_id == binding.plugin_id
            for item in items
        ):
            raise PluginError(f"duplicate capability binding: {binding.capability_id}")
        items.append(binding)

    def all(self, capability_id: str | None = None) -> tuple[CapabilityBinding, ...]:
        values = (
            self._bindings.get(capability_id, [])
            if capability_id
            else [item for items in self._bindings.values() for item in items]
        )
        return tuple(
            sorted(
                values,
                key=lambda item: (
                    item.capability_id,
                    -item.priority,
                    item.cost,
                    item.latency_ms,
                    item.provider,
                ),
            )
        )

    def select(
        self,
        capability_id: str,
        *,
        mode: str = "AUTOMATIC",
        granted_permissions: Iterable[str] = (),
    ) -> CapabilityBinding | None:
        granted = set(granted_permissions)
        candidates = [
            item
            for item in self._bindings.get(capability_id, ())
            if item.enabled
            and item.available
            and set(item.required_permissions).issubset(granted)
        ]
        if mode == "LOCAL_ONLY":
            candidates = [item for item in candidates if item.privacy == "LOCAL"]
        if mode.startswith("BINDING:"):
            provider = mode.split(":", 1)[1]
            candidates = [item for item in candidates if item.provider == provider]
        if not candidates:
            return None
        return min(
            candidates,
            key=lambda item: (
                -item.priority,
                item.risk.value,
                item.cost,
                item.latency_ms,
                -item.reliability,
                item.provider,
            ),
        )

    def register_native(self, definitions: Iterable[Any]) -> None:
        for definition in definitions:
            for intent in definition.intents:
                self._intent_ids[intent] = definition.capability_id
            self.register(
                CapabilityBinding(
                    definition.capability_id,
                    "native",
                    definition.executor or "openclaw_capability_router",
                    cost=0,
                    risk=definition.risk,
                    provenance=definition.provenance or "LCO native",
                    priority=10,
                )
            )

    def register_plugin(self, record: PluginRecord) -> None:
        enabled = record.state == PluginState.ENABLED
        for capability in record.manifest.capabilities:
            capability_id = self._intent_ids.get(capability, capability)
            self.register(
                CapabilityBinding(
                    capability_id,
                    f"plugin:{record.manifest.plugin_id}",
                    "openclaw_capability_router",
                    record.manifest.plugin_id,
                    cost=0,
                    latency_ms=15,
                    risk=record.manifest.risk_level,
                    privacy="LOCAL",
                    required_permissions=record.approved_permissions,
                    provenance=record.source,
                    priority=20,
                    enabled=enabled,
                )
            )


class PluginSecurityScanner:
    """Non-executing package scan with plugin-specific declaration checks."""

    def __init__(self) -> None:
        self._base = SkillSecurityScanner()

    def scan(self, package: Path, manifest: PluginManifest) -> PluginScanResult:
        base = self._base.scan(package)
        findings = [item.as_dict() for item in base.findings]
        if "network_read" not in manifest.permissions.requested and any(
            item["rule"] == "network" for item in findings
        ):
            findings.append(
                {
                    "rule": "undeclared-network",
                    "severity": SkillRisk.HIGH.value,
                    "path": str(package),
                    "line": None,
                    "detail": "network reference is not declared",
                }
            )
        for dependency in manifest.dependencies:
            if "@" not in dependency and "==" not in dependency:
                findings.append(
                    {
                        "rule": "unpinned-dependency",
                        "severity": SkillRisk.MEDIUM.value,
                        "path": "plugin.json",
                        "line": None,
                        "detail": dependency,
                    }
                )
        order = {
            SkillRisk.LOW: 0,
            SkillRisk.MEDIUM: 1,
            SkillRisk.HIGH: 2,
            SkillRisk.CRITICAL: 3,
        }
        risk = max(
            (SkillRisk(item["severity"]) for item in findings),
            key=lambda item: order[item],
            default=SkillRisk.LOW,
        )
        return PluginScanResult(
            risk,
            risk not in {SkillRisk.HIGH, SkillRisk.CRITICAL},
            tuple(findings),
            "PROCESS_ISOLATION_ONLY",
        )


class PluginRegistry:
    """Atomic local metadata store.  It never stores credentials or source code."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.path = root / "plugin-registry.json"

    def load(self) -> dict[str, PluginRecord]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return {
            plugin_id: PluginRecord.from_dict(value)
            for plugin_id, value in raw.get("plugins", {}).items()
        }

    def save(self, records: dict[str, PluginRecord]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.path.with_suffix(".tmp")
        target.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "plugins": {
                        key: value.as_dict() for key, value in sorted(records.items())
                    },
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        os.replace(target, self.path)

    def get(self, plugin_id: str) -> PluginRecord:
        try:
            return self.load()[plugin_id]
        except KeyError as exc:
            raise PluginError(f"unknown plugin: {plugin_id}") from exc


class PluginInstaller:
    def __init__(self, root: Path, *, lco_version: str = "0.1.0a17") -> None:
        self.root = root.resolve()
        self.lco_version = lco_version
        self.registry = PluginRegistry(self.root)
        self.scanner = PluginSecurityScanner()
        self.quarantine = self.root / "quarantine"
        self.installed = self.root / "installed"
        self.rollback_root = self.root / "rollback"

    def analyze(self, source: Path) -> PluginRecord:
        source = _safe_package(source)
        manifest = load_manifest(source)
        _verify_checksum(source, manifest)
        if not _version_compatible(self.lco_version, manifest):
            return PluginRecord(
                manifest,
                PluginState.INCOMPATIBLE,
                str(source),
                "",
                reason="LCO version is incompatible",
            )
        destination = self.quarantine / manifest.plugin_id / manifest.version
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination, symlinks=False)
        scan = self.scanner.scan(destination, manifest)
        state = PluginState.REVIEW_REQUIRED if scan.passed else PluginState.REJECTED
        record = PluginRecord(
            manifest,
            state,
            str(source),
            str(destination),
            tests={"scan": scan.as_dict()},
        )
        records = self.registry.load()
        previous = records.get(manifest.plugin_id)
        if previous and previous.manifest.version != manifest.version:
            record.state = PluginState.UPDATE_AVAILABLE
        records[manifest.plugin_id] = record
        self.registry.save(records)
        return record

    def approve_install(
        self, plugin_id: str, granted_permissions: Iterable[str]
    ) -> PluginRecord:
        record = self.registry.get(plugin_id)
        if record.state not in {
            PluginState.REVIEW_REQUIRED,
            PluginState.UPDATE_AVAILABLE,
        }:
            raise PluginError("plugin is not awaiting installation approval")
        granted = tuple(sorted(set(granted_permissions)))
        if not set(record.manifest.permissions.requested).issubset(granted):
            raise PluginError("all required permissions must be explicitly granted")
        target = self.installed / plugin_id / record.manifest.version
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(record.package_path, target, symlinks=False)
        record.package_path = str(target)
        record.approved_permissions = granted
        record.state = PluginState.INSTALLED_DISABLED
        record.reason = "installed disabled; separate enable approval required"
        records = self.registry.load()
        records[plugin_id] = record
        self.registry.save(records)
        return record

    def enable(self, plugin_id: str) -> PluginRecord:
        record = self.registry.get(plugin_id)
        if record.state not in {PluginState.INSTALLED_DISABLED, PluginState.DISABLED}:
            raise PluginError("plugin cannot be enabled in its current state")
        if record.manifest.risk_level in {SkillRisk.HIGH, SkillRisk.CRITICAL}:
            raise PluginError("high-risk plugins require a separate security review")
        record.state = PluginState.ENABLED
        record.reason = "explicitly enabled"
        records = self.registry.load()
        records[plugin_id] = record
        self.registry.save(records)
        return record

    def disable(self, plugin_id: str) -> PluginRecord:
        record = self.registry.get(plugin_id)
        if record.state != PluginState.ENABLED:
            raise PluginError("only enabled plugins can be disabled")
        record.state = PluginState.DISABLED
        record.reason = "explicitly disabled"
        records = self.registry.load()
        records[plugin_id] = record
        self.registry.save(records)
        return record

    def remove(self, plugin_id: str) -> PluginRecord:
        record = self.registry.get(plugin_id)
        package = Path(record.package_path)
        if package.exists():
            snapshot = self.rollback_root / plugin_id / record.manifest.version
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            if snapshot.exists():
                shutil.rmtree(snapshot)
            shutil.copytree(package, snapshot, symlinks=False)
            shutil.rmtree(package)
            record.rollback_snapshot = str(snapshot)
        record.state = PluginState.REMOVED
        record.reason = "package removed; user documents are untouched"
        records = self.registry.load()
        records[plugin_id] = record
        self.registry.save(records)
        return record

    def check_update(self, source: Path) -> PluginRecord:
        return self.analyze(source)

    def rollback_update(self, plugin_id: str) -> PluginRecord:
        record = self.registry.get(plugin_id)
        snapshot = Path(record.rollback_snapshot)
        if not snapshot.exists():
            raise PluginError("no rollback snapshot is available")
        target = self.installed / plugin_id / record.manifest.version
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(snapshot, target, symlinks=False)
        record.package_path = str(target)
        record.state = PluginState.DISABLED
        record.reason = "restored from rollback snapshot"
        records = self.registry.load()
        records[plugin_id] = record
        self.registry.save(records)
        return record

    def sandbox_health(self) -> dict[str, Any]:
        self.root.mkdir(parents=True, exist_ok=True)
        result = SkillProcessSandbox().health_check(self.root)
        return {
            "status": result.status,
            "network_enabled": False,
            "os_isolation": "PROCESS_ISOLATION_ONLY",
            "stdout": result.stdout.strip(),
        }


class PluginManager:
    """Facade shared by CLI and GUI; native execution remains in the core."""

    def __init__(
        self,
        root: Path,
        *,
        lco_version: str = "0.1.0a17",
        native_definitions: Iterable[Any] = (),
    ) -> None:
        self.installer = PluginInstaller(root, lco_version=lco_version)
        self.secure_service = SecurePluginService(root / "secure-runtime")
        # This ephemeral fixture signer exists only to materialise LCO-owned test
        # packages.  It is never persisted, exported, or used as a production key.
        self._runtime_fixture_key = Ed25519PrivateKey.generate()
        fixture_public = self._runtime_fixture_key.public_key().public_bytes_raw()
        self._runtime_fixture_key_id = "lco-runtime-fixture-" + hashlib.sha256(fixture_public).hexdigest()[:16]
        self.secure_service.trust_store.add(
            public_trust_key(
                self._runtime_fixture_key_id,
                self._runtime_fixture_key,
                owner="LCO runtime fixture",
                trust_level=TrustLevel.OFFICIAL,
                allowed_plugin_ids=("lco-filesystem-worker", "lco-documents-worker"),
            ),
            actor="LCO runtime fixture bootstrap",
        )
        self._native_definitions = tuple(native_definitions)
        self.capabilities = DynamicCapabilityRegistry()
        self.refresh_bindings()

    def refresh_bindings(self) -> None:
        self.capabilities._bindings.clear()
        self.capabilities.register_native(self._native_definitions)
        for record in self.installer.registry.load().values():
            self.capabilities.register_plugin(record)
        for secure_record in self.secure_service.records().values():
            if secure_record.state not in {SecurePluginState.ENABLED, SecurePluginState.DISABLED, SecurePluginState.INSTALLED_DISABLED, SecurePluginState.ROLLED_BACK}:
                continue
            package = Path(secure_record.package_path) / "plugin.json"
            if not package.is_file():
                continue
            manifest = json.loads(package.read_text(encoding="utf-8"))
            for capability in manifest.get("capabilities", []):
                self.capabilities.register(
                    CapabilityBinding(
                        self.capabilities._intent_ids.get(str(capability), str(capability)),
                        f"plugin:{secure_record.plugin_id}",
                        "secure_plugin_runtime",
                        secure_record.plugin_id,
                        cost=0,
                        latency_ms=30,
                        risk=SkillRisk.LOW,
                        privacy="LOCAL",
                        required_permissions=tuple(manifest.get("permissions", {}).get("requested", ())),
                        provenance="signed LCO plugin runtime",
                        priority=30,
                        enabled=secure_record.state == SecurePluginState.ENABLED,
                    )
                )

    def marketplace(self) -> tuple[dict[str, Any], ...]:
        return tuple(item["manifest"] for item in official_plugin_packages())

    def install_official(
        self, plugin_id: str, permissions: Iterable[str]
    ) -> PluginRecord:
        package = next(
            (
                item["path"]
                for item in official_plugin_packages()
                if item["manifest"]["plugin_id"] == plugin_id
            ),
            None,
        )
        if package is None:
            raise PluginError("unknown local marketplace plugin")
        self.installer.analyze(package)
        record = self.installer.approve_install(plugin_id, permissions)
        self.refresh_bindings()
        return record

    def secure_runtime_marketplace(self) -> tuple[dict[str, Any], ...]:
        return (
            {
                "plugin_id": "lco-filesystem-worker",
                "version": "1.1.0",
                "capabilities": ["CREATE_TEXT_FILE", "READ_TEXT_FILE", "LIST_DIRECTORY", "COPY_FILE", "RENAME_FILE", "MOVE_FILE"],
                "permissions": ["filesystem_read", "filesystem_write", "filesystem_move"],
            },
            {
                "plugin_id": "lco-documents-worker",
                "version": "1.0.0",
                "capabilities": ["CREATE_MARKDOWN", "CREATE_CSV", "CREATE_NOTE", "CREATE_SIMPLE_TABLE"],
                "permissions": ["filesystem_read", "filesystem_write"],
            },
        )

    def install_secure_runtime_fixture(
        self, plugin_id: str, permissions: Iterable[str], *, version: str | None = None, broken: bool = False
    ) -> Any:
        descriptor = next((item for item in self.secure_runtime_marketplace() if item["plugin_id"] == plugin_id), None)
        if descriptor is None:
            raise PluginError("unknown secure runtime fixture")
        required = tuple(descriptor["permissions"])
        if not set(required).issubset(set(permissions)):
            raise PluginError("secure runtime fixture permissions require explicit approval")
        package = create_worker_source_package(
            self.installer.root / "secure-runtime-fixtures",
            plugin_id=plugin_id,
            version=version or str(descriptor["version"]),
            capabilities=tuple(descriptor["capabilities"]),
            permissions=required,
            private_key=self._runtime_fixture_key,
            key_id=self._runtime_fixture_key_id,
            broken=broken,
        )
        record = self.secure_service.install(package)
        self.refresh_bindings()
        return record

    def enable_secure_runtime(self, plugin_id: str) -> Any:
        record = self.secure_service.enable(plugin_id)
        self.refresh_bindings()
        return record

    def execute_secure_runtime(
        self,
        plugin_id: str,
        capability: str,
        inputs: dict[str, Any],
        *,
        allowed_paths: Iterable[Path],
        granted_permissions: Iterable[str],
    ) -> Any:
        return self.secure_service.execute(
            plugin_id,
            capability,
            inputs,
            allowed_paths=allowed_paths,
            granted_permissions=granted_permissions,
        )


class PluginContext(Protocol):
    plugin_id: str


class CapabilityProvider(Protocol):
    def capabilities(self) -> tuple[str, ...]: ...


class Executor(Protocol):
    def execute(
        self, context: PluginContext, payload: dict[str, Any]
    ) -> dict[str, Any]: ...


class Verifier(Protocol):
    def verify(self, result: dict[str, Any]) -> bool: ...


class RollbackHandler(Protocol):
    def rollback(self, context: PluginContext) -> None: ...


class HealthCheck(Protocol):
    def health_check(self) -> dict[str, Any]: ...


class LifecycleHooks(Protocol):
    def on_discover(self) -> None: ...
    def on_scan(self) -> None: ...
    def on_install(self) -> None: ...
    def on_enable(self) -> None: ...
    def on_disable(self) -> None: ...
    def on_update(self) -> None: ...
    def on_remove(self) -> None: ...
    def on_health_check(self) -> None: ...


def load_manifest(package: Path) -> PluginManifest:
    manifest_path = package / "plugin.json"
    if not manifest_path.is_file():
        raise PluginError("plugin.json is missing")
    if manifest_path.stat().st_size > 128_000:
        raise PluginError("manifest is too large")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PluginError("manifest is not valid UTF-8 JSON") from exc
    if not isinstance(raw, dict):
        raise PluginError("manifest must be an object")
    manifest = PluginManifest.from_dict(raw)
    if not (package / "README.md").is_file() or not (package / "LICENSE").is_file():
        raise PluginError("plugin requires README.md and LICENSE")
    entry = package / manifest.entry_point.replace(":", "/").replace(".", "/")
    if manifest.entry_point.startswith("src/") and not entry.exists():
        raise PluginError("declared entry point is missing")
    return manifest


def _safe_package(source: Path) -> Path:
    package = source.expanduser().resolve()
    if not package.is_dir():
        raise PluginError("plugin package directory is missing")
    for item in package.rglob("*"):
        if item.is_symlink():
            raise PluginError("symlinks are forbidden in plugin packages")
    return package


def _verify_checksum(package: Path, manifest: PluginManifest) -> None:
    digest = _package_digest(package)
    if manifest.checksum != f"sha256:{digest}":
        raise PluginError("plugin checksum does not match package contents")


def _package_digest(package: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in package.rglob("*") if item.is_file()):
        relative = path.relative_to(package).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        if relative == "plugin.json":
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
            payload["checksum"] = ""
            digest.update(
                json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
                    "utf-8"
                )
            )
        else:
            digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _version_compatible(current: str, manifest: PluginManifest) -> bool:
    return current >= manifest.minimum_lco_version and (
        manifest.maximum_lco_version is None or current <= manifest.maximum_lco_version
    )


def official_plugin_packages() -> tuple[dict[str, Any], ...]:
    """Materialise checksum-verified official fixture packages in a temp location."""
    root = Path(tempfile.gettempdir()) / "lco-official-plugin-marketplace"
    root.mkdir(parents=True, exist_ok=True)
    items: list[dict[str, Any]] = []
    fixtures = (
        (
            "lco-filesystem-essentials",
            "LCO Filesystem Essentials",
            "File e cartelle",
            (
                "CREATE_TEXT_FILE",
                "READ_TEXT_FILE",
                "LIST_DIRECTORY",
                "COPY_FILE",
                "RENAME_FILE",
                "MOVE_FILE",
            ),
            ("filesystem_read", "filesystem_write", "filesystem_move"),
        ),
        (
            "lco-documents-essentials",
            "LCO Documents Essentials",
            "Documenti",
            ("CREATE_MARKDOWN", "CREATE_CSV", "CREATE_NOTE", "WRITE_TEXT_FILE"),
            ("filesystem_read", "filesystem_write"),
        ),
        (
            "lco-web-read-only",
            "LCO Web Read-Only",
            "Web",
            (
                "SEARCH_WEB",
                "OPEN_PUBLIC_URL",
                "READ_PUBLIC_PAGE",
                "EXTRACT_VISIBLE_TEXT",
                "SUMMARIZE_PUBLIC_PAGE",
            ),
            ("network_read", "browser_read"),
        ),
    )
    for plugin_id, name, category, capabilities, permissions in fixtures:
        folder = root / plugin_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "src").mkdir(exist_ok=True)
        (folder / "tests").mkdir(exist_ok=True)
        (folder / "resources").mkdir(exist_ok=True)
        (folder / "README.md").write_text(
            f"# {name}\n\nOfficial declarative LCO fixture.\n", encoding="utf-8"
        )
        (folder / "LICENSE").write_text("LCO-Official\n", encoding="utf-8")
        payload = {
            "plugin_id": plugin_id,
            "name": name,
            "version": "1.0.0",
            "description": f"Official {category.lower()} bindings backed by verified LCO core executors.",
            "author": "LCO",
            "homepage": "local://lco/marketplace",
            "source_repository": "local://lco/official",
            "license": "LCO-Official",
            "minimum_lco_version": "0.1.0a17",
            "entry_point": "lco.plugins.official:DeclarativeBinding",
            "capabilities": list(capabilities),
            "permissions": {
                "requested": list(permissions),
                "optional": [],
                "allowed_paths": [],
                "allowed_domains": [],
                "timeout_seconds": 30,
                "rate_limit": 1,
                "max_output": 20000,
                "consent_required": True,
            },
            "dependencies": [],
            "risk_level": "LOW",
            "supported_platforms": ["Windows"],
            "update_source": "local://lco/marketplace",
            "checksum": "",
            "signature": "LCO-OFFICIAL-LOCAL",
            "rollback_strategy": "restore-previous-package",
            "category": category,
            "tags": ["official", "local-first"],
        }
        (folder / "plugin.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        payload["checksum"] = "sha256:" + _package_digest(folder)
        (folder / "plugin.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
        items.append({"manifest": payload, "path": folder})
    return tuple(items)
