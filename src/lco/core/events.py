# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered tests (event ordering) and event imports.

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any
from uuid import uuid4
from pydantic import BaseModel, Field

class EventType(StrEnum):
    GENERIC = "GenericEvent"

class Event(BaseModel):
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    session_id: str = ""
    correlation_id: str = ""
    source: str = ""
    severity: Any = None
