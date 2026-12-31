"""JSON-persisted economy metrics and explicit provider governance."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path


class MeasurementStatus(str, Enum):
    MEASURED = "MEASURED"
    ESTIMATED = "ESTIMATED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class EconomyRecord:
    task_id: str
    provider: str
    local: bool
    tokens: int | None
    cost: float | None
    elapsed_ms: float | None
    quality: float | None
    cycles: int
    escalation_reason: str = ""
    status: MeasurementStatus = MeasurementStatus.ESTIMATED


@dataclass(frozen=True)
class PayloadPreview:
    provider: str
    payload: str
    chars: int
    redacted: bool
    checksum: str


@dataclass(frozen=True)
class ConsentDecision:
    request_id: str
    granted: bool
    reason: str
    decided_by: str = "human"


@dataclass(frozen=True)
class GovernanceAudit:
    event_id: str
    request_id: str
    event: str
    allowed: bool
    reason: str
    checksum: str


@dataclass(frozen=True)
class LocalEconomyReport:
    records: tuple[EconomyRecord, ...]
    local_first_rate: float
    estimated_cost_avoided: float
    quality_per_cost: float | None
    quality_per_second: float | None


class EconomyLedger:
    schema_version = "lco.economy.v1"

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._records: list[EconomyRecord] = []
        self._audit: list[GovernanceAudit] = []

    def add(self, record: EconomyRecord) -> None:
        if not record.task_id or record.cycles < 0:
            raise ValueError("invalid economy record")
        self._records.append(record)

    def preview(self, provider: str, payload: str, *, redact: bool = True) -> PayloadPreview:
        if not provider or not payload.strip():
            raise ValueError("provider and payload are required")
        safe = "[REDACTED]" if redact else payload
        checksum = hashlib.sha256(safe.encode()).hexdigest()
        return PayloadPreview(provider, safe, len(safe), redact, checksum)

    def consent(self, decision: ConsentDecision) -> GovernanceAudit:
        event = "consent_granted" if decision.granted else "consent_denied"
        reason = decision.reason.strip() or "no reason provided"
        checksum = hashlib.sha256(f"{decision.request_id}|{event}|{reason}".encode()).hexdigest()
        audit = GovernanceAudit(decision.request_id, decision.request_id, event, decision.granted, reason, checksum)
        self._audit.append(audit)
        return audit

    def report(self, estimated_cloud_cost: float = 0.0) -> LocalEconomyReport:
        total = len(self._records)
        local = sum(record.local for record in self._records)
        qualities = [record.quality for record in self._records if record.quality is not None]
        costs = [record.cost for record in self._records if record.cost is not None and record.cost > 0]
        quality = sum(qualities) / len(qualities) if qualities else None
        total_cost = sum(costs) if costs else None
        elapsed = [record.elapsed_ms for record in self._records if record.elapsed_ms and record.elapsed_ms > 0]
        qpc = quality / total_cost if quality is not None and total_cost else None
        qps = quality / (sum(elapsed) / 1000) if quality is not None and elapsed else None
        return LocalEconomyReport(tuple(self._records), local / total if total else 0.0, estimated_cloud_cost - (total_cost or 0.0), qpc, qps)

    def persist(self) -> None:
        if self.path is None:
            return
        payload = {"schema": self.schema_version, "records": [asdict(item) | {"status": item.status.value} for item in self._records], "audit": [asdict(item) for item in self._audit]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix=self.path.name, dir=self.path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, sort_keys=True, indent=2)
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    @classmethod
    def load(cls, path: Path) -> "EconomyLedger":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema") != cls.schema_version:
            raise ValueError("unsupported economy schema")
        ledger = cls(path)
        for item in payload.get("records", []):
            item["status"] = MeasurementStatus(item.get("status", MeasurementStatus.UNKNOWN.value))
            ledger.add(EconomyRecord(**item))
        ledger._audit = [GovernanceAudit(**item) for item in payload.get("audit", [])]
        return ledger
