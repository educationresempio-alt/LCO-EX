from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any


@dataclass(frozen=True)
class UsabilityEvent:
    timestamp: str
    screen: str
    action: str
    scenario: str | None = None
    error: str | None = None
    cancelled: bool = False
    completed: bool = False
    elapsed_seconds: float | None = None


class UsabilityRecorder:
    """Opt-in local recorder that never stores request text or user files."""

    CSV_FIELDS = tuple(UsabilityEvent.__dataclass_fields__)

    def __init__(self, root: Path, enabled: bool = False) -> None:
        self.root = root
        self.enabled = enabled
        self.path = root / "events.json"
        self._lock = Lock()

    @classmethod
    def from_environment(cls) -> "UsabilityRecorder":
        enabled = os.getenv("LCO_USABILITY_TEST_MODE", "").lower() in {
            "1",
            "true",
            "yes",
        }
        root = Path(os.getenv("LCO_USABILITY_STATE", ".lco-state/usability"))
        return cls(root, enabled=enabled)

    def record(
        self,
        screen: str,
        action: str,
        *,
        scenario: str | None = None,
        error: str | None = None,
        cancelled: bool = False,
        completed: bool = False,
        elapsed_seconds: float | None = None,
    ) -> None:
        if not self.enabled:
            return
        event = UsabilityEvent(
            datetime.now(timezone.utc).isoformat(),
            screen,
            action,
            scenario,
            error,
            cancelled,
            completed,
            elapsed_seconds,
        )
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            events = self._read()
            events.append(asdict(event))
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            temporary.replace(self.path)

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return payload if isinstance(payload, list) else []

    def export(self, destination: Path) -> tuple[Path, Path]:
        events = self._read() if self.enabled or self.path.exists() else []
        destination.parent.mkdir(parents=True, exist_ok=True)
        json_path = destination.with_suffix(".json")
        csv_path = destination.with_suffix(".csv")
        json_path.write_text(json.dumps(events, ensure_ascii=False, indent=2), encoding="utf-8")
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=self.CSV_FIELDS)
            writer.writeheader()
            writer.writerows(events)
        return json_path, csv_path

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()
