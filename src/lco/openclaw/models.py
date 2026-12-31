"""Serializable contracts for the governed OpenClaw compatibility layer."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


class SkillImportState(StrEnum):
    DISCOVERED = "DISCOVERED"
    SCANNING = "SCANNING"
    QUARANTINED = "QUARANTINED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    APPROVED_DISABLED = "APPROVED_DISABLED"
    APPROVED_ENABLED = "APPROVED_ENABLED"
    REJECTED = "REJECTED"
    UPDATE_AVAILABLE = "UPDATE_AVAILABLE"
    BROKEN = "BROKEN"


class SkillRisk(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


@dataclass(frozen=True)
class SkillMetadata:
    name: str
    description: str = ""
    version: str = "unknown"
    author: str = "unknown"
    license: str = "UNKNOWN_LICENSE"
    required_tools: tuple[str, ...] = ()
    prerequisites: tuple[str, ...] = ()
    environment_variables: tuple[str, ...] = ()
    instructions: str = ""
    examples: tuple[str, ...] = ()
    declared_risks: tuple[str, ...] = ()
    dependencies: tuple[str, ...] = ()
    entry_point: str = ""
    source_path: str = ""
    source_hash: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {
            "required_tools": list(self.required_tools),
            "prerequisites": list(self.prerequisites),
            "environment_variables": list(self.environment_variables),
            "examples": list(self.examples),
            "declared_risks": list(self.declared_risks),
            "dependencies": list(self.dependencies),
        }


@dataclass(frozen=True)
class PermissionManifest:
    """Explicit permissions; empty collections mean deny-by-default."""

    filesystem_read: bool = False
    filesystem_write: bool = False
    filesystem_delete: bool = False
    network_read: bool = False
    network_write: bool = False
    browser_read: bool = False
    browser_interact: bool = False
    shell: bool = False
    process_start: bool = False
    credentials: bool = False
    user_confirmation: bool = True
    allowed_paths: tuple[str, ...] = ()
    allowed_domains: tuple[str, ...] = ()
    rate_limit: int = 1
    timeout_seconds: float = 30.0
    max_output: int = 20_000
    risk_level: SkillRisk = SkillRisk.MEDIUM

    def validate(self) -> "PermissionManifest":
        if self.rate_limit < 1 or self.timeout_seconds <= 0 or self.max_output < 1:
            raise ValueError("invalid permission limits")
        if self.credentials or self.filesystem_delete or self.shell:
            raise ValueError("dangerous permissions require an explicit project review")
        return self

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"risk_level": self.risk_level.value}


@dataclass(frozen=True)
class SkillScanFinding:
    rule: str
    severity: SkillRisk
    path: str
    line: int | None
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"severity": self.severity.value}


@dataclass(frozen=True)
class SkillScanResult:
    risk: SkillRisk
    findings: tuple[SkillScanFinding, ...] = ()
    files_scanned: int = 0
    bytes_scanned: int = 0
    passed: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "risk": self.risk.value,
            "findings": [finding.as_dict() for finding in self.findings],
            "files_scanned": self.files_scanned,
            "bytes_scanned": self.bytes_scanned,
            "passed": self.passed,
        }


@dataclass(frozen=True)
class ImportedSkill:
    skill_id: str
    metadata: SkillMetadata
    state: SkillImportState
    scan: SkillScanResult
    permissions: PermissionManifest
    quarantine_path: str
    source_url: str = ""
    repository: str = ""
    commit: str = ""
    imported_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def as_dict(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "metadata": self.metadata.as_dict(),
            "state": self.state.value,
            "scan": self.scan.as_dict(),
            "permissions": self.permissions.as_dict(),
            "quarantine_path": self.quarantine_path,
            "source_url": self.source_url,
            "repository": self.repository,
            "commit": self.commit,
            "imported_at": self.imported_at,
        }


@dataclass(frozen=True)
class ImportResult:
    imported: ImportedSkill
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CapabilityDefinition:
    capability_id: str
    name: str
    description: str
    source_skill: str
    enabled: bool = False
    risk: SkillRisk = SkillRisk.MEDIUM
    permissions: PermissionManifest = field(default_factory=PermissionManifest)
    intents: tuple[str, ...] = ()
    parameters: tuple[str, ...] = ()
    executor: str = ""
    verification: tuple[str, ...] = ()
    human_result_template: str = ""
    provenance: str = ""
    version: str = "1"
    status: str = "TIER_1_DISCOVERED"
    requires_confirmation: bool = True
    last_checked: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {
            "risk": self.risk.value,
            "permissions": self.permissions.as_dict(),
            "intents": list(self.intents),
            "parameters": list(self.parameters),
            "verification": list(self.verification),
        }
