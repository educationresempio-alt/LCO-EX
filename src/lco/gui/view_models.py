from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import StrEnum


class WorkMode(StrEnum):
    ORCHESTRATED = "orchestrated"
    LOCAL_ONLY = "local_only"


@dataclass(frozen=True)
class WorkPlan:
    objective: str
    mode: WorkMode
    local_work: str
    codex_work: str
    data_preview: str
    max_steps: int = 3
    estimated_minutes: int = 2
    requires_local_confirmation: bool = False

    @property
    def needs_consent(self) -> bool:
        return self.requires_local_confirmation or (
            self.mode is WorkMode.ORCHESTRATED and bool(self.codex_work)
        )

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class AssistantDefinition:
    name: str
    purpose: str
    folders: tuple[str, ...]
    mode: WorkMode
    max_steps: int
    always_confirm: str
    stop_condition: str
