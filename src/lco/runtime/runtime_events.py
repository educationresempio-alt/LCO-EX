from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone

@dataclass(frozen=True)
class RuntimeEvent:
    event_type: str
    cycle_id: str
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
