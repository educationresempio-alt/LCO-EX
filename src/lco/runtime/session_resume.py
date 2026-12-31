from __future__ import annotations
import json
from pathlib import Path
from .supervisor_state import WorkChainState


class SessionResumeManager:
    def __init__(self, path: Path):
        self.path = path

    def save(self, state: WorkChainState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(state.as_dict(), sort_keys=True, indent=2), encoding="utf-8"
        )

    def load(self) -> WorkChainState | None:
        if not self.path.exists():
            return None
        return WorkChainState(**json.loads(self.path.read_text(encoding="utf-8")))
