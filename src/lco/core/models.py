# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered controller, orchestrator call sites and pydantic usage.

from datetime import datetime, timezone
from typing import Any
from pydantic import BaseModel, ConfigDict, Field

class LCOModel(BaseModel):
    model_config = ConfigDict(extra="allow")

def utc_now() -> datetime:
    return datetime.now(timezone.utc)

class ProjectReference(LCOModel):
    path: str = ""
    root_path: Any = None
    name: str = ""

class TaskRequest(LCOModel):
    task_id: str = ""
    title: str
    description: str = ""
    mode: str = "ANALYSIS_ONLY"
    priority: str = "NORMAL"
    repository: ProjectReference | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
