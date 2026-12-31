from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class SelfHostPersistence:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def write(self, name: str, payload: dict[str, Any]) -> None:
        target = self.root / name
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temporary.replace(target)

    def read(self, name: str) -> dict[str, Any] | None:
        target = self.root / name
        if not target.exists():
            return None
        return json.loads(target.read_text(encoding="utf-8"))
