"""Translate reviewed skill metadata into LCO capability contracts."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import CapabilityDefinition, ImportedSkill, SkillImportState


@dataclass(frozen=True)
class ActionContract:
    name: str
    input_schema: dict[str, str]
    requires_confirmation: bool = True


@dataclass(frozen=True)
class PolicyRequirement:
    permissions: tuple[str, ...]
    risk: str
    human_approval: bool = True


@dataclass(frozen=True)
class ExecutorBinding:
    name: str
    available: bool = False


@dataclass(frozen=True)
class VerificationContract:
    checks: tuple[str, ...] = ("effect-observed", "lco-finalization",)


@dataclass(frozen=True)
class HumanResultTemplate:
    success: str = "Risultato da verificare e finalizzare da LCO"
    failure: str = "La capability non è stata finalizzata"


@dataclass(frozen=True)
class AuditContract:
    schema: str = "lco.openclaw-audit.v1"
    provenance_required: bool = True


@dataclass(frozen=True)
class RollbackContract:
    supported: bool = False
    compensation: str = ""


class OpenClawSkillAdapter:
    """Adapter is metadata-only until LCO supplies an approved executor binding."""

    def __init__(self, skill: ImportedSkill, executor: Callable[..., object] | None = None) -> None:
        self.skill = skill
        self.executor = executor

    def capability(self) -> CapabilityDefinition:
        return CapabilityDefinition(
            capability_id=f"openclaw:{self.skill.skill_id}",
            name=self.skill.metadata.name,
            description=self.skill.metadata.description,
            source_skill=self.skill.skill_id,
            enabled=self.skill.state is SkillImportState.APPROVED_ENABLED,
            risk=self.skill.scan.risk,
            permissions=self.skill.permissions,
        )

    def contracts(self) -> dict[str, object]:
        return {
            "capability": self.capability().as_dict(),
            "action": ActionContract(self.skill.metadata.name, {"objective": "string"}).__dict__,
            "policy": PolicyRequirement(tuple(key for key, value in self.skill.permissions.as_dict().items() if value is True), self.skill.scan.risk.value).__dict__,
            "executor": ExecutorBinding("lco-approved-binding", self.executor is not None).__dict__,
            "verification": VerificationContract().__dict__,
            "result": HumanResultTemplate().__dict__,
            "audit": AuditContract().__dict__,
            "rollback": RollbackContract().__dict__,
        }

    def execute(self, **_: object) -> object:
        if self.skill.state is not SkillImportState.APPROVED_ENABLED:
            raise PermissionError("OpenClaw skill is not enabled by explicit LCO approval")
        if self.executor is None:
            raise RuntimeError("no approved LCO executor binding is available")
        return self.executor(**_)
