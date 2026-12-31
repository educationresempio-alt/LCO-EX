"""Versioned action policy and append-only persistent audit storage."""
from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class RiskLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True)
class PolicyDecision:
    action: str
    risk: RiskLevel
    allowed: bool
    reason: str
    confirmations_required: int = 1


class ActionPolicy:
    def __init__(self, rules: dict[str, RiskLevel] | None = None) -> None:
        self.rules = rules or {"create_folder": RiskLevel.MEDIUM, "open_data_folder": RiskLevel.LOW, "run_diagnostics": RiskLevel.LOW, "show_status": RiskLevel.LOW, "export_report": RiskLevel.MEDIUM}
        if any(not isinstance(level, RiskLevel) for level in self.rules.values()):
            raise ValueError("invalid policy risk level")

    def decide(self, action: str) -> PolicyDecision:
        risk = self.rules.get(action, RiskLevel.BLOCKED)
        return PolicyDecision(action, risk, risk is not RiskLevel.BLOCKED, "allowlisted policy" if risk is not RiskLevel.BLOCKED else "action is blocked", 2 if risk is RiskLevel.HIGH else 1)


@dataclass(frozen=True)
class PersistentAuditRecord:
    action_id: str
    action: str
    state: str
    detail: str
    timestamp: str
    checksum: str
    schema: str = "lco.action-audit.v1"


class PersistentActionAuditStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("audit store is corrupted") from exc
        if not isinstance(payload, dict) or payload.get("schema") != "lco.action-audit.v1" or not isinstance(payload.get("records"), list):
            raise ValueError("unsupported audit schema")
        return payload["records"]

    def append(self, action_id: str, action: str, state: str, detail: str) -> PersistentAuditRecord:
        records = self._read()
        timestamp = datetime.now(timezone.utc).isoformat()
        canonical = json.dumps({"action_id": action_id, "action": action, "state": state, "detail": detail, "timestamp": timestamp}, sort_keys=True)
        record = PersistentAuditRecord(action_id, action, state, detail[:240], timestamp, hashlib.sha256(canonical.encode()).hexdigest())
        records.append(record.__dict__)
        payload = json.dumps({"schema": "lco.action-audit.v1", "records": records}, indent=2, sort_keys=True)
        fd, temp = tempfile.mkstemp(dir=self.path.parent, prefix="audit-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return record

    def records(self) -> list[PersistentAuditRecord]:
        return [PersistentAuditRecord(**item) for item in self._read()]

    def export(self, destination: Path, *, fmt: str = "json") -> Path:
        records = self.records()
        destination.parent.mkdir(parents=True, exist_ok=True)
        if fmt.lower() == "csv":
            with destination.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(PersistentAuditRecord.__dataclass_fields__))
                writer.writeheader()
                writer.writerows(record.__dict__ for record in records)
        else:
            destination.write_text(json.dumps({"schema": "lco.action-audit.v1", "records": [record.__dict__ for record in records]}, indent=2, sort_keys=True), encoding="utf-8")
        return destination


class ActionHistoryQuery:
    def __init__(self, store: PersistentActionAuditStore) -> None:
        self.store = store

    def filter(self, *, state: str | None = None, action: str | None = None, day: str | None = None) -> list[PersistentAuditRecord]:
        return [record for record in self.store.records() if (state is None or record.state == state) and (action is None or record.action == action) and (day is None or record.timestamp.startswith(day))]
