from __future__ import annotations
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

@dataclass(frozen=True)
class ProjectSnapshot:
    snapshot_id: str
    version: str
    branch: str
    test_status: str
    worktree_status: str
    providers: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    captured_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]: return asdict(self)
