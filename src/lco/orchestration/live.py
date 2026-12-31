"""Persistent, governed multi-provider orchestration.

The module models provider work and recovery locally.  It never reads provider
credentials and never turns a provider response into a completed job: only the
local verification gate can do that.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from hashlib import sha256
import json
from pathlib import Path
import shutil
from typing import Any, Iterable
from uuid import uuid4

from lco.providers import CapabilityDiscovery
from lco.runtime.runtime_persistence import RuntimePersistence


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _redact(value: Any) -> Any:
    """Keep audit useful without retaining secrets or complete prompts."""
    if isinstance(value, dict):
        return {
            str(key): "[REDACTED]"
            if any(word in str(key).casefold() for word in ("token", "secret", "password", "cookie", "key"))
            else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "…[truncated]"
    return value


class ProviderId(str, Enum):
    CODEX = "codex"
    KIMI = "kimi"
    LOCAL = "local"


class MeasurementKind(str, Enum):
    MEASURED = "MEASURED"
    ESTIMATED = "ESTIMATED"
    UNAVAILABLE = "UNAVAILABLE"


class JobState(str, Enum):
    CREATED = "CREATED"
    PLANNED = "PLANNED"
    QUEUED = "QUEUED"
    ASSIGNED = "ASSIGNED"
    RUNNING = "RUNNING"
    WAITING_PROVIDER = "WAITING_PROVIDER"
    WAITING_HUMAN_APPROVAL = "WAITING_HUMAN_APPROVAL"
    PAUSED = "PAUSED"
    PAUSED_QUOTA_KIMI = "PAUSED_QUOTA_KIMI"
    PAUSED_QUOTA_CODEX = "PAUSED_QUOTA_CODEX"
    PAUSED_AUTH_REQUIRED = "PAUSED_AUTH_REQUIRED"
    PAUSED_LOCAL_MODEL_ERROR = "PAUSED_LOCAL_MODEL_ERROR"
    PAUSED_NETWORK_ERROR = "PAUSED_NETWORK_ERROR"
    PAUSED_TOOL_ERROR = "PAUSED_TOOL_ERROR"
    REASSIGNMENT_PENDING = "REASSIGNMENT_PENDING"
    RESUMING = "RESUMING"
    VERIFYING = "VERIFYING"
    COMPLETED = "COMPLETED"
    FAILED_RECOVERABLE = "FAILED_RECOVERABLE"
    FAILED_NON_RECOVERABLE = "FAILED_NON_RECOVERABLE"
    CANCELLED = "CANCELLED"
    ROLLING_BACK = "ROLLING_BACK"
    ROLLED_BACK = "ROLLED_BACK"


class OrchestrationProfile(str, Enum):
    MAX_PERFORMANCE = "MAX_PERFORMANCE"
    BALANCED = "BALANCED"
    ECONOMICAL = "ECONOMICAL"
    PRIVACY = "PRIVACY"
    MANUAL = "MANUAL"
    GOVERNED_AUTONOMOUS = "GOVERNED_AUTONOMOUS"
    CUSTOM = "CUSTOM"


class ErrorClass(str, Enum):
    NONE = "NONE"
    QUOTA_KIMI = "QUOTA_KIMI"
    QUOTA_CODEX = "QUOTA_CODEX"
    RATE_LIMIT = "RATE_LIMIT"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    ACCOUNT_CHANGED = "ACCOUNT_CHANGED"
    SESSION_CLOSED = "SESSION_CLOSED"
    NETWORK = "NETWORK"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    OLLAMA_OFFLINE = "OLLAMA_OFFLINE"
    MODEL_MISSING = "MODEL_MISSING"
    MEMORY_INSUFFICIENT = "MEMORY_INSUFFICIENT"
    CONTEXT_TOO_LONG = "CONTEXT_TOO_LONG"
    TIMEOUT = "TIMEOUT"
    PORT_CONFLICT = "PORT_CONFLICT"
    PROCESS_TERMINATED = "PROCESS_TERMINATED"
    QUALITY_INSUFFICIENT = "QUALITY_INSUFFICIENT"
    TOOL_ERROR = "TOOL_ERROR"
    UNKNOWN = "UNKNOWN"


class OrchestrationError(ValueError):
    pass


@dataclass(frozen=True)
class ProviderAccount:
    provider_id: ProviderId
    alias: str
    fingerprint: str
    declared_plan: str = ""
    verified_plan: str | None = None
    available: bool = True
    created_at: str = field(default_factory=_now)

    @classmethod
    def create(
        cls, provider_id: ProviderId, alias: str, declared_plan: str = ""
    ) -> "ProviderAccount":
        clean = alias.strip()
        if not clean:
            raise OrchestrationError("account alias is required")
        digest = sha256(f"{provider_id.value}:{clean}".encode("utf-8")).hexdigest()
        return cls(provider_id, clean[:80], digest, declared_plan.strip()[:120])

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id.value,
            "alias": self.alias,
            "fingerprint": self.fingerprint,
            "declared_plan": self.declared_plan,
            "verified_plan": self.verified_plan,
            "available": self.available,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class TelemetryValue:
    value: float | int | str | None
    kind: MeasurementKind
    unit: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "kind": self.kind.value, "unit": self.unit}


@dataclass(frozen=True)
class ProviderStatus:
    provider_id: ProviderId
    available: bool
    executable: str = ""
    version: str = ""
    authenticated: bool | None = None
    endpoint: str = ""
    models: tuple[str, ...] = ()
    latency_ms: TelemetryValue = field(
        default_factory=lambda: TelemetryValue(None, MeasurementKind.UNAVAILABLE, "ms")
    )
    quota: TelemetryValue = field(
        default_factory=lambda: TelemetryValue(None, MeasurementKind.UNAVAILABLE)
    )
    speed: TelemetryValue = field(
        default_factory=lambda: TelemetryValue(None, MeasurementKind.UNAVAILABLE, "units/s")
    )
    last_error: ErrorClass = ErrorClass.NONE
    heartbeat_at: str = field(default_factory=_now)
    hardware: dict[str, TelemetryValue] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id.value,
            "available": self.available,
            "executable": self.executable,
            "version": self.version,
            "authenticated": self.authenticated,
            "endpoint": self.endpoint,
            "models": list(self.models),
            "latency_ms": self.latency_ms.as_dict(),
            "quota": self.quota.as_dict(),
            "speed": self.speed.as_dict(),
            "last_error": self.last_error.value,
            "heartbeat_at": self.heartbeat_at,
            "hardware": {key: value.as_dict() for key, value in self.hardware.items()},
        }


@dataclass(frozen=True)
class JobAttempt:
    attempt_id: str
    provider_id: ProviderId
    account_fingerprint: str = ""
    state: JobState = JobState.ASSIGNED
    started_at: str = field(default_factory=_now)
    finished_at: str | None = None
    error: ErrorClass = ErrorClass.NONE
    output_summary: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "attempt_id": self.attempt_id,
            "provider_id": self.provider_id.value,
            "account_fingerprint": self.account_fingerprint,
            "state": self.state.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "error": self.error.value,
            "output_summary": self.output_summary,
        }


@dataclass(frozen=True)
class JobCheckpoint:
    checkpoint_id: str
    reason: str
    state: JobState
    attempt_id: str | None
    files: tuple[str, ...]
    baseline_hash: str
    created_at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "reason": self.reason,
            "state": self.state.value,
            "attempt_id": self.attempt_id,
            "files": list(self.files),
            "baseline_hash": self.baseline_hash,
            "created_at": self.created_at,
        }


@dataclass
class OrchestrationJob:
    job_id: str
    task_id: str
    project_id: str
    objective: str
    profile: OrchestrationProfile
    state: JobState = JobState.CREATED
    phase: str = "intake"
    provider_id: ProviderId | None = None
    account_fingerprint: str = ""
    attempts: list[JobAttempt] = field(default_factory=list)
    checkpoints: list[JobCheckpoint] = field(default_factory=list)
    files_modified: list[str] = field(default_factory=list)
    baseline_hash: str = ""
    lock_id: str = ""
    pause_reason: ErrorClass = ErrorClass.NONE
    recommended_action: str = "plan and queue"
    telemetry: dict[str, TelemetryValue] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "task_id": self.task_id,
            "project_id": self.project_id,
            "objective": self.objective,
            "profile": self.profile.value,
            "state": self.state.value,
            "phase": self.phase,
            "provider_id": self.provider_id.value if self.provider_id else None,
            "account_fingerprint": self.account_fingerprint,
            "attempts": [item.as_dict() for item in self.attempts],
            "checkpoints": [item.as_dict() for item in self.checkpoints],
            "files_modified": list(self.files_modified),
            "baseline_hash": self.baseline_hash,
            "lock_id": self.lock_id,
            "pause_reason": self.pause_reason.value,
            "recommended_action": self.recommended_action,
            "progress_percent": self.progress_percent,
            "current_activity": self.phase,
            "telemetry": {key: value.as_dict() for key, value in self.telemetry.items()},
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "OrchestrationJob":
        attempts = [
            JobAttempt(
                attempt_id=str(item["attempt_id"]),
                provider_id=ProviderId(item["provider_id"]),
                account_fingerprint=str(item.get("account_fingerprint", "")),
                state=JobState(item.get("state", JobState.ASSIGNED.value)),
                started_at=str(item.get("started_at", _now())),
                finished_at=item.get("finished_at"),
                error=ErrorClass(item.get("error", ErrorClass.NONE.value)),
                output_summary=str(item.get("output_summary", "")),
            )
            for item in payload.get("attempts", [])
        ]
        checkpoints = [
            JobCheckpoint(
                checkpoint_id=str(item["checkpoint_id"]),
                reason=str(item.get("reason", "")),
                state=JobState(item["state"]),
                attempt_id=item.get("attempt_id"),
                files=tuple(str(path) for path in item.get("files", [])),
                baseline_hash=str(item.get("baseline_hash", "")),
                created_at=str(item.get("created_at", _now())),
            )
            for item in payload.get("checkpoints", [])
        ]
        telemetry = {
            str(key): TelemetryValue(
                item.get("value"), MeasurementKind(item.get("kind", MeasurementKind.UNAVAILABLE.value)), str(item.get("unit", ""))
            )
            for key, item in dict(payload.get("telemetry", {})).items()
        }
        return cls(
            job_id=str(payload["job_id"]), task_id=str(payload["task_id"]),
            project_id=str(payload["project_id"]), objective=str(payload["objective"]),
            profile=OrchestrationProfile(payload["profile"]), state=JobState(payload["state"]),
            phase=str(payload.get("phase", "intake")),
            provider_id=ProviderId(payload["provider_id"]) if payload.get("provider_id") else None,
            account_fingerprint=str(payload.get("account_fingerprint", "")), attempts=attempts,
            checkpoints=checkpoints, files_modified=[str(item) for item in payload.get("files_modified", [])],
            baseline_hash=str(payload.get("baseline_hash", "")), lock_id=str(payload.get("lock_id", "")),
            pause_reason=ErrorClass(payload.get("pause_reason", ErrorClass.NONE.value)),
            recommended_action=str(payload.get("recommended_action", "")), telemetry=telemetry,
            created_at=str(payload.get("created_at", _now())), updated_at=str(payload.get("updated_at", _now())),
        )

    @property
    def progress_percent(self) -> int:
        values = {
            JobState.CREATED: 0, JobState.PLANNED: 10, JobState.QUEUED: 20,
            JobState.ASSIGNED: 30, JobState.RUNNING: 55, JobState.WAITING_PROVIDER: 60,
            JobState.WAITING_HUMAN_APPROVAL: 25, JobState.VERIFYING: 85,
            JobState.COMPLETED: 100, JobState.ROLLED_BACK: 100,
            JobState.CANCELLED: 100,
        }
        return values.get(self.state, 0)


class PersistentStateStore:
    """Atomic job/account/lock storage plus redacted append-only audit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.persistence = RuntimePersistence(root)

    def _load(self, name: str, default: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.persistence.load(name)
        except (FileNotFoundError, json.JSONDecodeError):
            return default

    def load_jobs(self) -> dict[str, OrchestrationJob]:
        payload = self._load("live_orchestration_jobs.json", {"jobs": []})
        return {job.job_id: job for item in payload.get("jobs", []) if isinstance(item, dict) for job in [OrchestrationJob.from_dict(item)]}

    def save_jobs(self, jobs: Iterable[OrchestrationJob]) -> None:
        self.persistence.save(
            "live_orchestration_jobs.json",
            {"schema": "lco.live-orchestration.jobs.v1", "jobs": [job.as_dict() for job in jobs]},
        )

    def load_accounts(self) -> dict[str, ProviderAccount]:
        payload = self._load("live_orchestration_accounts.json", {"accounts": []})
        items = {}
        for item in payload.get("accounts", []):
            if not isinstance(item, dict):
                continue
            account = ProviderAccount(
                ProviderId(item["provider_id"]), str(item["alias"]), str(item["fingerprint"]),
                str(item.get("declared_plan", "")), item.get("verified_plan"), bool(item.get("available", True)),
                str(item.get("created_at", _now())),
            )
            items[account.fingerprint] = account
        return items

    def save_accounts(self, accounts: Iterable[ProviderAccount]) -> None:
        self.persistence.save(
            "live_orchestration_accounts.json",
            {"schema": "lco.live-orchestration.accounts.v1", "accounts": [item.as_dict() for item in accounts]},
        )

    def load_locks(self) -> dict[str, dict[str, Any]]:
        return dict(self._load("live_orchestration_locks.json", {"locks": {}}).get("locks", {}))

    def save_locks(self, locks: dict[str, dict[str, Any]]) -> None:
        self.persistence.save("live_orchestration_locks.json", {"schema": "lco.live-orchestration.locks.v1", "locks": locks})

    def save_checkpoint(self, checkpoint: JobCheckpoint, job: OrchestrationJob) -> None:
        self.persistence.save(
            f"live_orchestration_checkpoint_{checkpoint.checkpoint_id}.json",
            {"schema": "lco.live-orchestration.checkpoint.v1", "checkpoint": checkpoint.as_dict(), "job": job.as_dict()},
        )

    def audit(self, event: str, payload: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / "live_orchestration_audit.jsonl"
        entry = {"timestamp": _now(), "event": event, "payload": _redact(payload)}
        with target.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")


class ProviderRegistry:
    """Discovery is read-only; authentication remains unknown unless a client exposes it safely."""

    def __init__(self, ollama_endpoint: str | None = None) -> None:
        self.ollama_endpoint = ollama_endpoint

    def discover(self) -> dict[ProviderId, ProviderStatus]:
        report = CapabilityDiscovery(self.ollama_endpoint).discover()
        tool_map = {item.name: item for item in report.tools}
        codex = tool_map.get("codex")
        kimi_path = shutil.which("kimi") or shutil.which("kimi-cli")
        ollama = next((item for item in report.providers if item.name == "ollama"), None)
        hardware = {
            "cpu_count": TelemetryValue(report.hardware.cpu_count, MeasurementKind.MEASURED, "cores"),
            "ram": TelemetryValue(report.hardware.memory_bytes, MeasurementKind.MEASURED if report.hardware.memory_bytes else MeasurementKind.UNAVAILABLE, "bytes"),
            "vram": TelemetryValue(report.hardware.vram_bytes, MeasurementKind.UNAVAILABLE, "bytes"),
        }
        return {
            ProviderId.CODEX: ProviderStatus(ProviderId.CODEX, bool(codex and codex.installed), executable=shutil.which("codex") or "", version=codex.version if codex else "", authenticated=None),
            ProviderId.KIMI: ProviderStatus(ProviderId.KIMI, bool(kimi_path), executable=kimi_path or "", authenticated=None),
            ProviderId.LOCAL: ProviderStatus(ProviderId.LOCAL, bool(ollama and ollama.available), executable=shutil.which("ollama") or "", endpoint=ollama.endpoint if ollama else "", models=ollama.models if ollama else (), latency_ms=TelemetryValue(ollama.latency_ms if ollama else None, MeasurementKind.MEASURED if ollama and ollama.latency_ms is not None else MeasurementKind.UNAVAILABLE, "ms"), hardware=hardware),
        }


class ProviderAccountRegistry:
    """Persistence boundary for metadata-only provider accounts."""

    def __init__(self, store: PersistentStateStore) -> None:
        self.store = store

    def register(self, account: ProviderAccount) -> ProviderAccount:
        accounts = self.store.load_accounts()
        accounts[account.fingerprint] = account
        self.store.save_accounts(accounts.values())
        return account

    def list(self, provider_id: ProviderId | None = None) -> tuple[ProviderAccount, ...]:
        accounts = self.store.load_accounts().values()
        return tuple(
            item for item in accounts if provider_id is None or item.provider_id is provider_id
        )


class TelemetryCollector:
    """Explicitly labels measured, estimated, and unavailable telemetry."""

    def record(
        self,
        job: OrchestrationJob,
        name: str,
        value: float | int | str | None,
        kind: MeasurementKind,
        unit: str = "",
    ) -> TelemetryValue:
        telemetry = TelemetryValue(value, kind, unit)
        job.telemetry[name] = telemetry
        return telemetry


class LiveProviderHealthMonitor:
    """Read-only health snapshots; it does not start, stop, or configure providers."""

    def __init__(self, registry: ProviderRegistry) -> None:
        self.registry = registry

    def snapshot(self) -> dict[ProviderId, ProviderStatus]:
        return self.registry.discover()


class QuotaErrorClassifier:
    """Classify only explicit provider signals, never arbitrary prose."""

    _codes = {
        ProviderId.KIMI: {
            "QUOTA_EXHAUSTED": ErrorClass.QUOTA_KIMI, "RATE_LIMIT": ErrorClass.RATE_LIMIT,
            "AUTH_EXPIRED": ErrorClass.AUTH_REQUIRED, "ACCOUNT_CHANGED": ErrorClass.ACCOUNT_CHANGED,
            "SESSION_CLOSED": ErrorClass.SESSION_CLOSED, "NETWORK_ERROR": ErrorClass.NETWORK,
            "INVALID_RESPONSE": ErrorClass.INVALID_RESPONSE,
        },
        ProviderId.CODEX: {
            "QUOTA_EXHAUSTED": ErrorClass.QUOTA_CODEX, "RATE_LIMIT": ErrorClass.RATE_LIMIT,
            "AUTH_EXPIRED": ErrorClass.AUTH_REQUIRED, "ACCOUNT_CHANGED": ErrorClass.ACCOUNT_CHANGED,
            "SESSION_INTERRUPTED": ErrorClass.SESSION_CLOSED, "PROCESS_EXITED": ErrorClass.PROCESS_TERMINATED,
            "INCOMPLETE_RESULT": ErrorClass.INVALID_RESPONSE, "INVALID_OUTPUT": ErrorClass.INVALID_RESPONSE,
        },
        ProviderId.LOCAL: {
            "OLLAMA_OFFLINE": ErrorClass.OLLAMA_OFFLINE, "MODEL_NOT_FOUND": ErrorClass.MODEL_MISSING,
            "OUT_OF_MEMORY": ErrorClass.MEMORY_INSUFFICIENT, "CONTEXT_LENGTH": ErrorClass.CONTEXT_TOO_LONG,
            "TIMEOUT": ErrorClass.TIMEOUT, "PORT_IN_USE": ErrorClass.PORT_CONFLICT,
            "INVALID_JSON": ErrorClass.INVALID_RESPONSE, "PROCESS_EXITED": ErrorClass.PROCESS_TERMINATED,
            "QUALITY_INSUFFICIENT": ErrorClass.QUALITY_INSUFFICIENT,
        },
    }

    def classify(self, provider: ProviderId, *, exit_code: int | None = None, http_status: int | None = None, structured_code: str = "") -> ErrorClass:
        code = structured_code.strip().upper()
        if code in self._codes[provider]:
            return self._codes[provider][code]
        if http_status == 429:
            return ErrorClass.RATE_LIMIT
        if http_status in {401, 403}:
            return ErrorClass.AUTH_REQUIRED
        if exit_code is not None and exit_code != 0:
            return ErrorClass.TOOL_ERROR
        return ErrorClass.UNKNOWN


@dataclass(frozen=True)
class RoutingRecommendation:
    primary: ProviderId | None
    alternatives: tuple[ProviderId, ...]
    reason: str
    needs_human_consent: bool


class TaskFallbackRouter:
    def choose(self, profile: OrchestrationProfile, statuses: dict[ProviderId, ProviderStatus], *, privacy_sensitive: bool = False) -> RoutingRecommendation:
        available = [provider for provider, status in statuses.items() if status.available]
        if privacy_sensitive or profile is OrchestrationProfile.PRIVACY:
            primary = ProviderId.LOCAL if ProviderId.LOCAL in available else None
            return RoutingRecommendation(primary, tuple(item for item in available if item is not primary), "privacy requires a local provider", False)
        order = {
            OrchestrationProfile.ECONOMICAL: (ProviderId.LOCAL, ProviderId.KIMI, ProviderId.CODEX),
            OrchestrationProfile.BALANCED: (ProviderId.LOCAL, ProviderId.CODEX, ProviderId.KIMI),
            OrchestrationProfile.MAX_PERFORMANCE: (ProviderId.CODEX, ProviderId.KIMI, ProviderId.LOCAL),
            OrchestrationProfile.MANUAL: (),
            OrchestrationProfile.GOVERNED_AUTONOMOUS: (ProviderId.LOCAL, ProviderId.CODEX, ProviderId.KIMI),
            OrchestrationProfile.CUSTOM: (ProviderId.LOCAL, ProviderId.CODEX, ProviderId.KIMI),
            OrchestrationProfile.PRIVACY: (ProviderId.LOCAL,),
        }[profile]
        primary = next((item for item in order if item in available), None)
        return RoutingRecommendation(primary, tuple(item for item in available if item is not primary), "minimum sufficient available provider", primary in {ProviderId.CODEX, ProviderId.KIMI})


class ConcurrencyLockManager:
    def __init__(self, store: PersistentStateStore) -> None:
        self.store = store

    def acquire(self, task_id: str, files: Iterable[str], owner: str, ttl_seconds: int = 300) -> str:
        if ttl_seconds <= 0:
            raise OrchestrationError("lock ttl must be positive")
        now = datetime.now(UTC).timestamp()
        requested = {str(item) for item in files}
        locks = self.store.load_locks()
        active = {
            lock_id: item for lock_id, item in locks.items()
            if float(item.get("expires_at", 0)) > now
        }
        for item in active.values():
            if requested & set(item.get("files", [])):
                raise OrchestrationError("conflicting file lock")
        lock_id = _id("lock")
        active[lock_id] = {"task_id": task_id, "files": sorted(requested), "owner": owner, "expires_at": now + ttl_seconds, "heartbeat_at": _now()}
        self.store.save_locks(active)
        return lock_id

    def heartbeat(self, lock_id: str, ttl_seconds: int = 300) -> None:
        locks = self.store.load_locks()
        if lock_id not in locks:
            raise OrchestrationError("lock not found")
        locks[lock_id]["expires_at"] = datetime.now(UTC).timestamp() + ttl_seconds
        locks[lock_id]["heartbeat_at"] = _now()
        self.store.save_locks(locks)

    def release(self, lock_id: str) -> None:
        locks = self.store.load_locks()
        locks.pop(lock_id, None)
        self.store.save_locks(locks)

    def cleanup_expired(self) -> tuple[str, ...]:
        now = datetime.now(UTC).timestamp()
        locks = self.store.load_locks()
        expired = tuple(lock_id for lock_id, value in locks.items() if float(value.get("expires_at", 0)) <= now)
        for lock_id in expired:
            locks.pop(lock_id, None)
        if expired:
            self.store.save_locks(locks)
        return expired


class LiveOrchestrationEngine:
    _transitions = {
        JobState.CREATED: {JobState.PLANNED, JobState.CANCELLED},
        JobState.PLANNED: {JobState.QUEUED, JobState.CANCELLED},
        JobState.QUEUED: {
            JobState.ASSIGNED, JobState.WAITING_HUMAN_APPROVAL, JobState.CANCELLED,
            JobState.REASSIGNMENT_PENDING,
            JobState.PAUSED, JobState.PAUSED_QUOTA_KIMI, JobState.PAUSED_QUOTA_CODEX,
            JobState.PAUSED_AUTH_REQUIRED, JobState.PAUSED_LOCAL_MODEL_ERROR,
            JobState.PAUSED_NETWORK_ERROR, JobState.PAUSED_TOOL_ERROR,
        },
        JobState.ASSIGNED: {
            JobState.RUNNING, JobState.PAUSED, JobState.CANCELLED, JobState.REASSIGNMENT_PENDING,
            JobState.PAUSED_QUOTA_KIMI, JobState.PAUSED_QUOTA_CODEX, JobState.PAUSED_AUTH_REQUIRED,
            JobState.PAUSED_LOCAL_MODEL_ERROR, JobState.PAUSED_NETWORK_ERROR, JobState.PAUSED_TOOL_ERROR,
        },
        JobState.RUNNING: {
            JobState.WAITING_PROVIDER, JobState.VERIFYING, JobState.FAILED_RECOVERABLE, JobState.PAUSED,
            JobState.REASSIGNMENT_PENDING, JobState.PAUSED_QUOTA_KIMI, JobState.PAUSED_QUOTA_CODEX,
            JobState.PAUSED_AUTH_REQUIRED, JobState.PAUSED_LOCAL_MODEL_ERROR,
            JobState.PAUSED_NETWORK_ERROR, JobState.PAUSED_TOOL_ERROR,
        },
        JobState.WAITING_PROVIDER: {
            JobState.VERIFYING, JobState.FAILED_RECOVERABLE, JobState.PAUSED, JobState.REASSIGNMENT_PENDING,
            JobState.PAUSED_QUOTA_KIMI, JobState.PAUSED_QUOTA_CODEX, JobState.PAUSED_AUTH_REQUIRED,
            JobState.PAUSED_LOCAL_MODEL_ERROR, JobState.PAUSED_NETWORK_ERROR, JobState.PAUSED_TOOL_ERROR,
        },
        JobState.WAITING_HUMAN_APPROVAL: {JobState.QUEUED, JobState.CANCELLED},
        JobState.PAUSED: {JobState.RESUMING, JobState.CANCELLED, JobState.ROLLING_BACK},
        JobState.PAUSED_QUOTA_KIMI: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.PAUSED_QUOTA_CODEX: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.PAUSED_AUTH_REQUIRED: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.PAUSED_LOCAL_MODEL_ERROR: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.PAUSED_NETWORK_ERROR: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.PAUSED_TOOL_ERROR: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.REASSIGNMENT_PENDING: {JobState.ASSIGNED, JobState.CANCELLED},
        JobState.RESUMING: {JobState.QUEUED, JobState.FAILED_RECOVERABLE},
        JobState.VERIFYING: {JobState.COMPLETED, JobState.FAILED_RECOVERABLE, JobState.FAILED_NON_RECOVERABLE},
        JobState.FAILED_RECOVERABLE: {JobState.RESUMING, JobState.REASSIGNMENT_PENDING, JobState.ROLLING_BACK, JobState.CANCELLED},
        JobState.ROLLING_BACK: {JobState.ROLLED_BACK, JobState.FAILED_NON_RECOVERABLE},
        JobState.COMPLETED: set(), JobState.FAILED_NON_RECOVERABLE: set(), JobState.CANCELLED: set(), JobState.ROLLED_BACK: set(),
    }

    def __init__(self, store: PersistentStateStore, registry: ProviderRegistry | None = None) -> None:
        self.store = store
        self.registry = registry or ProviderRegistry()
        self.classifier = QuotaErrorClassifier()
        self.router = TaskFallbackRouter()
        self.locks = ConcurrencyLockManager(store)
        self.accounts = ProviderAccountRegistry(store)
        self.telemetry = TelemetryCollector()
        self.health = LiveProviderHealthMonitor(self.registry)
        self.jobs = store.load_jobs()
        expired = self.locks.cleanup_expired()
        if expired:
            self.store.audit("expired_locks_released", {"lock_ids": list(expired)})

    def create_job(self, project_id: str, objective: str, profile: OrchestrationProfile = OrchestrationProfile.BALANCED, task_id: str | None = None, baseline_hash: str = "") -> OrchestrationJob:
        if not project_id.strip() or not objective.strip():
            raise OrchestrationError("project_id and objective are required")
        job = OrchestrationJob(_id("job"), task_id or _id("task"), project_id.strip(), objective.strip()[:2000], profile, baseline_hash=baseline_hash)
        self.jobs[job.job_id] = job
        self._checkpoint(job, "before planning")
        self._transition(job, JobState.PLANNED, "planning", "plan and queue")
        self._transition(job, JobState.QUEUED, "queue", "select compatible provider")
        return job

    def register_account(self, account: ProviderAccount) -> ProviderAccount:
        self.accounts.register(account)
        self.store.audit("account_registered", account.as_dict())
        return account

    def approve_assignment(self, job_id: str) -> OrchestrationJob:
        """Record human consent before a cloud provider may be selected."""
        job = self._job(job_id)
        if job.state is not JobState.WAITING_HUMAN_APPROVAL:
            raise OrchestrationError("job is not waiting for approval")
        self._transition(job, JobState.QUEUED, "consent approved", "assign approved provider")
        self.store.audit("provider_consent_approved", {"job_id": job.job_id})
        return job

    def assign(self, job_id: str, provider_id: ProviderId, *, account_fingerprint: str = "", files: Iterable[str] = (), consent: bool = False) -> OrchestrationJob:
        job = self._job(job_id)
        statuses = self.registry.discover()
        status = statuses[provider_id]
        if not status.available:
            return self.pause_for_error(job_id, provider_id, ErrorClass.OLLAMA_OFFLINE if provider_id is ProviderId.LOCAL else ErrorClass.TOOL_ERROR)
        if provider_id is not ProviderId.LOCAL and not consent:
            self._transition(job, JobState.WAITING_HUMAN_APPROVAL, "consent", "approve provider payload")
            return job
        if job.state is JobState.REASSIGNMENT_PENDING:
            self._checkpoint(job, "before reassignment")
        elif job.state not in {JobState.QUEUED, JobState.RESUMING}:
            raise OrchestrationError(f"job cannot be assigned from {job.state.value}")
        lock_id = self.locks.acquire(job.task_id, files, job.job_id)
        job.lock_id = lock_id
        job.provider_id = provider_id
        job.account_fingerprint = account_fingerprint
        attempt = JobAttempt(_id("attempt"), provider_id, account_fingerprint)
        job.attempts.append(attempt)
        self._transition(job, JobState.ASSIGNED, "assigned", "start provider attempt")
        return job

    def start_attempt(self, job_id: str) -> OrchestrationJob:
        job = self._job(job_id)
        self._transition(job, JobState.RUNNING, "provider execution", "await provider result")
        return job

    def provider_result(self, job_id: str, attempt_id: str, *, output_summary: str, files_modified: Iterable[str] = ()) -> OrchestrationJob:
        job = self._job(job_id)
        if job.state not in {JobState.RUNNING, JobState.WAITING_PROVIDER}:
            raise OrchestrationError("provider result is not expected")
        if not job.attempts or job.attempts[-1].attempt_id != attempt_id:
            raise OrchestrationError("attempt does not belong to active job")
        previous = job.attempts[-1]
        job.attempts[-1] = JobAttempt(previous.attempt_id, previous.provider_id, previous.account_fingerprint, JobState.VERIFYING, previous.started_at, _now(), ErrorClass.NONE, output_summary[:500])
        job.files_modified = sorted(set(str(item) for item in files_modified))
        self._checkpoint(job, "after unverified provider result")
        self._transition(job, JobState.VERIFYING, "local verification", "LCO verification required")
        return job

    def record_telemetry(
        self,
        job_id: str,
        name: str,
        value: float | int | str | None,
        kind: MeasurementKind,
        unit: str = "",
    ) -> TelemetryValue:
        job = self._job(job_id)
        telemetry = self.telemetry.record(job, name, value, kind, unit)
        job.updated_at = _now()
        self.store.save_jobs(self.jobs.values())
        self.store.audit(
            "telemetry_recorded",
            {"job_id": job_id, "name": name, **telemetry.as_dict()},
        )
        return telemetry

    def verify(self, job_id: str, *, diff_allowed: bool, parsed: bool, compiled: bool, linted: bool, tests_passed: bool, post_condition: bool, orphan_processes: int = 0) -> OrchestrationJob:
        job = self._job(job_id)
        if job.state is not JobState.VERIFYING:
            raise OrchestrationError("only verification state may be accepted")
        passed = all((diff_allowed, parsed, compiled, linted, tests_passed, post_condition, orphan_processes == 0))
        if passed:
            self._checkpoint(job, "verified result")
            self._transition(job, JobState.COMPLETED, "completed", "none")
            self._release_lock(job)
        else:
            job.pause_reason = ErrorClass.QUALITY_INSUFFICIENT
            self._transition(job, JobState.FAILED_RECOVERABLE, "verification failed", "retry, reassign, or rollback")
        return job

    def pause_for_error(self, job_id: str, provider: ProviderId, error: ErrorClass) -> OrchestrationJob:
        job = self._job(job_id)
        paused = {
            ErrorClass.QUOTA_KIMI: JobState.PAUSED_QUOTA_KIMI,
            ErrorClass.QUOTA_CODEX: JobState.PAUSED_QUOTA_CODEX,
            ErrorClass.AUTH_REQUIRED: JobState.PAUSED_AUTH_REQUIRED,
            ErrorClass.OLLAMA_OFFLINE: JobState.PAUSED_LOCAL_MODEL_ERROR,
            ErrorClass.MODEL_MISSING: JobState.PAUSED_LOCAL_MODEL_ERROR,
            ErrorClass.MEMORY_INSUFFICIENT: JobState.PAUSED_LOCAL_MODEL_ERROR,
            ErrorClass.NETWORK: JobState.PAUSED_NETWORK_ERROR,
        }.get(error, JobState.PAUSED_TOOL_ERROR)
        if job.state not in {JobState.QUEUED, JobState.ASSIGNED, JobState.RUNNING, JobState.WAITING_PROVIDER}:
            raise OrchestrationError(f"job cannot be paused from {job.state.value}")
        job.provider_id = provider
        job.pause_reason = error
        self._checkpoint(job, f"provider pause: {error.value}")
        self._transition(job, paused, "paused", self._recommend(error))
        self._release_lock(job)
        return job

    def pause(self, job_id: str, reason: ErrorClass = ErrorClass.TOOL_ERROR) -> OrchestrationJob:
        job = self._job(job_id)
        return self.pause_for_error(job_id, job.provider_id or ProviderId.LOCAL, reason)

    def resume(self, job_id: str) -> OrchestrationJob:
        job = self._job(job_id)
        if not job.state.value.startswith("PAUSED") and job.state is not JobState.FAILED_RECOVERABLE:
            raise OrchestrationError("job is not resumable")
        self._transition(job, JobState.RESUMING, "resume", "rebuild minimum resume package")
        self._transition(job, JobState.QUEUED, "queue", "select compatible provider")
        return job

    def reassign(self, job_id: str, provider_id: ProviderId, *, account_fingerprint: str = "", files: Iterable[str] = (), consent: bool = False) -> OrchestrationJob:
        job = self._job(job_id)
        if job.state in {JobState.COMPLETED, JobState.CANCELLED, JobState.ROLLED_BACK, JobState.FAILED_NON_RECOVERABLE}:
            raise OrchestrationError("terminal job cannot be reassigned")
        if job.state is not JobState.REASSIGNMENT_PENDING:
            self._checkpoint(job, "before reassignment")
            self._transition(job, JobState.REASSIGNMENT_PENDING, "reassignment", "assign compatible provider")
        return self.assign(job_id, provider_id, account_fingerprint=account_fingerprint, files=files, consent=consent)

    def rollback(self, job_id: str) -> OrchestrationJob:
        job = self._job(job_id)
        if job.state is not JobState.FAILED_RECOVERABLE and not job.state.value.startswith("PAUSED"):
            raise OrchestrationError("rollback requires a recoverable or paused job")
        self._checkpoint(job, "before rollback")
        self._transition(job, JobState.ROLLING_BACK, "rollback", "restore verified checkpoint")
        self._transition(job, JobState.ROLLED_BACK, "rolled back", "none")
        self._release_lock(job)
        return job

    def recovery_plan(self, job_id: str) -> dict[str, Any]:
        """Return a safe, non-executing plan for a suspended job."""
        job = self._job(job_id)
        if not (job.state.value.startswith("PAUSED") or job.state is JobState.FAILED_RECOVERABLE):
            raise OrchestrationError("recovery plan requires a paused or recoverable job")
        actions = {
            ErrorClass.QUOTA_KIMI: ("wait_for_provider", "reassign"),
            ErrorClass.QUOTA_CODEX: ("wait_for_provider", "reassign"),
            ErrorClass.AUTH_REQUIRED: ("human_login", "resume"),
            ErrorClass.OLLAMA_OFFLINE: ("check_local_service", "reassign"),
            ErrorClass.MODEL_MISSING: ("select_installed_model", "reassign"),
            ErrorClass.MEMORY_INSUFFICIENT: ("reduce_context", "select_smaller_local_model"),
            ErrorClass.NETWORK: ("bounded_retry", "reassign"),
        }.get(job.pause_reason, ("inspect_audit", "retry_or_reassign"))
        return {
            "job_id": job.job_id,
            "state": job.state.value,
            "reason": job.pause_reason.value,
            "actions": list(actions),
            "requires_human_action": ErrorClass.AUTH_REQUIRED is job.pause_reason,
        }

    def resume_package(self, job_id: str) -> dict[str, Any]:
        """Minimal, redacted package used to rebuild a resumed assignment."""
        job = self._job(job_id)
        return {
            "job_id": job.job_id,
            "task_id": job.task_id,
            "project_id": job.project_id,
            "objective": job.objective[:500],
            "state": job.state.value,
            "provider_id": job.provider_id.value if job.provider_id else None,
            "files_modified": list(job.files_modified),
            "last_checkpoint": job.checkpoints[-1].as_dict() if job.checkpoints else None,
            "constraints": ["no credentials", "local verification required", "human consent for cloud"],
        }

    def dashboard(self) -> dict[str, Any]:
        statuses = self.registry.discover()
        jobs = list(self.jobs.values())
        suspended = [job for job in jobs if job.state.value.startswith("PAUSED") or job.state is JobState.FAILED_RECOVERABLE]
        return {
            "providers": {key.value: value.as_dict() for key, value in statuses.items()},
            "jobs": [job.as_dict() for job in sorted(jobs, key=lambda item: item.created_at)],
            "suspended_jobs": [job.as_dict() for job in suspended],
            "summary": {
                "total": len(jobs), "completed": sum(job.state is JobState.COMPLETED for job in jobs),
                "suspended": len(suspended), "active": sum(job.state in {JobState.ASSIGNED, JobState.RUNNING, JobState.VERIFYING} for job in jobs),
            },
        }

    def _job(self, job_id: str) -> OrchestrationJob:
        try:
            return self.jobs[job_id]
        except KeyError as exc:
            raise OrchestrationError("job not found") from exc

    def _checkpoint(self, job: OrchestrationJob, reason: str) -> JobCheckpoint:
        payload = json.dumps(job.as_dict(), sort_keys=True).encode("utf-8")
        checkpoint = JobCheckpoint(_id("checkpoint"), reason, job.state, job.attempts[-1].attempt_id if job.attempts else None, tuple(job.files_modified), sha256(payload).hexdigest())
        job.checkpoints.append(checkpoint)
        self.store.save_checkpoint(checkpoint, job)
        self.store.audit("checkpoint", {"job_id": job.job_id, **checkpoint.as_dict()})
        return checkpoint

    def _transition(self, job: OrchestrationJob, target: JobState, phase: str, recommended_action: str) -> None:
        if target not in self._transitions[job.state]:
            raise OrchestrationError(f"invalid transition {job.state.value} -> {target.value}")
        previous = job.state
        job.state, job.phase, job.recommended_action, job.updated_at = target, phase, recommended_action, _now()
        self.store.save_jobs(self.jobs.values())
        self.store.audit("job_transition", {"job_id": job.job_id, "from": previous.value, "to": target.value, "phase": phase, "recommended_action": recommended_action})

    def _release_lock(self, job: OrchestrationJob) -> None:
        if job.lock_id:
            self.locks.release(job.lock_id)
            job.lock_id = ""
            self.store.save_jobs(self.jobs.values())

    @staticmethod
    def _recommend(error: ErrorClass) -> str:
        if error in {ErrorClass.QUOTA_KIMI, ErrorClass.QUOTA_CODEX}:
            return "wait for quota or reassign after explicit consent"
        if error is ErrorClass.AUTH_REQUIRED:
            return "complete official provider login, then resume"
        if error in {ErrorClass.OLLAMA_OFFLINE, ErrorClass.MODEL_MISSING, ErrorClass.MEMORY_INSUFFICIENT}:
            return "check local model availability or reassign"
        return "inspect audit, retry with bounded backoff, or reassign"


class LiveOrchestrationService:
    """Composition boundary used by CLI and GUI."""

    def __init__(self, state_root: Path | None = None, ollama_endpoint: str | None = None) -> None:
        self.store = PersistentStateStore(state_root or Path(".lco-state") / "live-orchestration")
        self.engine = LiveOrchestrationEngine(self.store, ProviderRegistry(ollama_endpoint))

    def status(self) -> dict[str, Any]:
        return self.engine.dashboard()
