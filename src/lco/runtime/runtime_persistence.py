from __future__ import annotations
import json
import os
import time
from pathlib import Path
from typing import Any

class RuntimePersistence:
    def __init__(self, root: Path): self.root = root
    def save(self, name: str, payload: dict[str, Any]) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / name
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        last_error: PermissionError | None = None
        for attempt in range(5):
            try:
                os.replace(temp, target)
                last_error = None
                break
            except PermissionError as exc:
                last_error = exc
                if attempt == 4:
                    break
                time.sleep(0.02 * (attempt + 1))
        if last_error is not None:
            raise last_error
        return target
    def load(self, name: str) -> dict[str, Any]: return json.loads((self.root / name).read_text(encoding="utf-8"))
