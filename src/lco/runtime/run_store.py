"""Persistent run observability, cooperative stop and crash recovery."""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4


class ProductRunStatus(StrEnum):
    IDLE = "IDLE"
    PREPARING = "PREPARING"
    PLANNING = "PLANNING"
    RUNNING = "RUNNING"
    WAITING_TOOL = "WAITING_TOOL"
    VERIFYING = "VERIFYING"
    FIXING = "FIXING"
    COMPLETED = "COMPLETED"
    STOPPED = "STOPPED"
    ROLLED_BACK = "ROLLED_BACK"
    ERROR = "ERROR"
    INTERRUPTED = "INTERRUPTED"
    RECOVERABLE = "RECOVERABLE"


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class RunRecord:
    run_id: str
    agent_id: str
    task: str
    created_at: str
    started_at: str = ""
    completed_at: str = ""
    status: ProductRunStatus = ProductRunStatus.IDLE
    provider: str = ""
    model: str = ""
    planner_state: str = ""
    verifier_state: str = ""
    retry_count: int = 0
    files_changed: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    error: str = ""
    rollback_state: str = ""
    process_id: int | None = None
    phase: str = ""
    progress: float = 0.0
    last_tool: str = ""
    events: tuple[dict[str, Any], ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        payload["files_changed"] = list(self.files_changed)
        payload["artifacts"] = list(self.artifacts)
        payload["events"] = list(self.events)
        return payload


class RunStore:
    """One JSON file per run; writes are atomic and recoverable."""

    ACTIVE = {
        ProductRunStatus.PREPARING,
        ProductRunStatus.PLANNING,
        ProductRunStatus.RUNNING,
        ProductRunStatus.WAITING_TOOL,
        ProductRunStatus.VERIFYING,
        ProductRunStatus.FIXING,
    }

    def __init__(self, root: Path) -> None:
        self.root = root.resolve() / "runs"
        self.root.mkdir(parents=True, exist_ok=True)

    def create(
        self,
        task: str,
        *,
        agent_id: str = "lco",
        provider: str = "",
        model: str = "",
        run_id: str | None = None,
    ) -> RunRecord:
        if not task.strip():
            raise ValueError("task is required")
        record = RunRecord(run_id or f"run-{uuid4().hex}", agent_id, task, _now(), provider=provider, model=model)
        self._save(record)
        return record

    def get(self, run_id: str) -> RunRecord:
        path = self.root / f"{run_id}.json"
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise KeyError(run_id) from exc
        return self._from_dict(raw)

    def list(self) -> tuple[RunRecord, ...]:
        records: list[RunRecord] = []
        for path in sorted(self.root.glob("run-*.json")):
            try:
                records.append(self._from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
        return tuple(sorted(records, key=lambda item: (item.created_at, item.run_id), reverse=True))

    def update(self, run_id: str, **changes: Any) -> RunRecord:
        current = self.get(run_id)
        if "status" in changes:
            changes["status"] = ProductRunStatus(changes["status"])
        if "files_changed" in changes:
            changes["files_changed"] = tuple(str(item) for item in changes["files_changed"])
        if "artifacts" in changes:
            changes["artifacts"] = tuple(str(item) for item in changes["artifacts"])
        if "events" in changes:
            changes["events"] = tuple(changes["events"])
        if "progress" in changes:
            changes["progress"] = max(0.0, min(1.0, float(changes["progress"])))
        if changes.get("status") is ProductRunStatus.COMPLETED or changes.get("status") in {ProductRunStatus.ERROR, ProductRunStatus.STOPPED, ProductRunStatus.ROLLED_BACK, ProductRunStatus.INTERRUPTED}:
            changes.setdefault("completed_at", _now())
        updated = replace(current, **changes)
        self._save(updated)
        return updated

    def append_event(self, run_id: str, message: str, *, phase: str = "", status: ProductRunStatus | str | None = None, **metadata: Any) -> RunRecord:
        current = self.get(run_id)
        event = {"timestamp": _now(), "message": message[:1000], "phase": phase, **metadata}
        events = (*current.events, event)[-200:]
        changes: dict[str, Any] = {"events": events, "phase": phase or current.phase}
        if status is not None:
            changes["status"] = ProductRunStatus(status)
        return self.update(run_id, **changes)

    def stop(self, run_id: str, reason: str = "stop requested") -> RunRecord:
        return self.update(run_id, status=ProductRunStatus.STOPPED, error=reason, phase="stopped")

    def recover(self, process_alive: Callable[[int], bool] | None = None) -> tuple[RunRecord, ...]:
        alive = process_alive or self._process_alive
        recovered: list[RunRecord] = []
        for record in self.list():
            if record.status not in self.ACTIVE:
                continue
            if record.process_id is not None and alive(record.process_id):
                continue
            recovered.append(self.update(record.run_id, status=ProductRunStatus.INTERRUPTED, error="processe non più attivo dopo riavvio", phase="recovery"))
        return tuple(recovered)

    def summary(self) -> dict[str, Any]:
        records = self.list()
        counts = {status.value: sum(item.status is status for item in records) for status in ProductRunStatus}
        latest = records[0].as_dict() if records else None
        return {"counts": counts, "latest": latest}

    @staticmethod
    def _process_alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    @staticmethod
    def _from_dict(raw: dict[str, Any]) -> RunRecord:
        return RunRecord(
            run_id=str(raw["run_id"]),
            agent_id=str(raw.get("agent_id", "lco")),
            task=str(raw.get("task", "")),
            created_at=str(raw.get("created_at", "")),
            started_at=str(raw.get("started_at", "")),
            completed_at=str(raw.get("completed_at", "")),
            status=ProductRunStatus(raw.get("status", ProductRunStatus.IDLE.value)),
            provider=str(raw.get("provider", "")),
            model=str(raw.get("model", "")),
            planner_state=str(raw.get("planner_state", "")),
            verifier_state=str(raw.get("verifier_state", "")),
            retry_count=int(raw.get("retry_count", 0)),
            files_changed=tuple(str(item) for item in raw.get("files_changed", ())),
            artifacts=tuple(str(item) for item in raw.get("artifacts", ())),
            error=str(raw.get("error", "")),
            rollback_state=str(raw.get("rollback_state", "")),
            process_id=int(raw["process_id"]) if raw.get("process_id") is not None else None,
            phase=str(raw.get("phase", "")),
            progress=float(raw.get("progress", 0.0)),
            last_tool=str(raw.get("last_tool", "")),
            events=tuple(item for item in raw.get("events", ()) if isinstance(item, dict)),
            metadata=dict(raw.get("metadata", {})) if isinstance(raw.get("metadata", {}), dict) else {},
        )

    def _save(self, record: RunRecord) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=f"{record.run_id}-", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(record.as_dict(), handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
            temporary = Path(temp_name)
            for attempt in range(4):
                try:
                    temporary.replace(self.root / f"{record.run_id}.json")
                    return
                except PermissionError:
                    if attempt == 3:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            if os.path.exists(temp_name):
                try:
                    os.unlink(temp_name)
                except OSError:
                    pass
