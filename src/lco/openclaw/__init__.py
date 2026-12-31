"""Governed, read-only OpenClaw/AgentSkills compatibility layer.

The package intentionally imports skill *metadata* only.  A discovered skill is
quarantined and disabled until a human review promotes it; no skill text is
ever treated as executable code by this package.
"""

from .models import (
    CapabilityDefinition,
    ImportResult,
    ImportedSkill,
    PermissionManifest,
    SkillImportState,
    SkillMetadata,
    SkillScanFinding,
    SkillScanResult,
    SkillRisk,
)
from .skills import AgentSkillParser, OpenClawSkillImporter, SkillParseError
from .scanner import SkillSecurityScanner
from .adapter import OpenClawSkillAdapter
from .tools import FilesystemToolSurface, ToolPermissionError
from .clawhub import ClawHubClient, ClawHubError
from .capabilities import (
    CapabilityError,
    CapabilityRequest,
    OpenClawCapabilityRegistry,
    OpenClawCapabilityRouter,
    PublicWebClient,
    default_capabilities,
)
from .sandbox import SandboxError, SandboxResult, SkillProcessSandbox

__all__ = [
    "AgentSkillParser",
    "CapabilityDefinition",
    "CapabilityError",
    "CapabilityRequest",
    "ClawHubClient",
    "ClawHubError",
    "FilesystemToolSurface",
    "ImportResult",
    "ImportedSkill",
    "OpenClawSkillAdapter",
    "OpenClawSkillImporter",
    "OpenClawCapabilityRegistry",
    "OpenClawCapabilityRouter",
    "PermissionManifest",
    "SkillImportState",
    "SkillMetadata",
    "SkillParseError",
    "SkillScanFinding",
    "SkillScanResult",
    "SkillRisk",
    "SkillSecurityScanner",
    "ToolPermissionError",
    "PublicWebClient",
    "default_capabilities",
    "SandboxError",
    "SandboxResult",
    "SkillProcessSandbox",
]
