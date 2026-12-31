"""Persistent models for the Codex development supervisor.

The supervisor stores only operational metadata and sanitized paths.  It never
stores credentials, prompts' secret contents, or model reasoning transcripts in
the state record; raw stdout/stderr remain in the run-specific evidence files.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class CodexRunStatus(StrEnum):
    PENDING = "PENDING"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    IDLE_WARNING = "IDLE_WARNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMED_OUT = "TIMED_OUT"
    INTERRUPTED = "INTERRUPTED"
    RESUMING = "RESUMING"
    RESTARTING = "RESTARTING"
    WAITING_SUPERVISOR = "WAITING_SUPERVISOR"
    WAITING_USER = "WAITING_USER"
    STOPPED = "STOPPED"
    SAFE_ABORT = "SAFE_ABORT"


class SupervisorLoopStatus(StrEnum):
    IDLE = "IDLE"
    READY = "READY"
    RUNNING_CODEX = "RUNNING_CODEX"
    ANALYZING_RESULT = "ANALYZING_RESULT"
    WAITING_DECISION = "WAITING_DECISION"
    ADVANCING = "ADVANCING"
    FIXING = "FIXING"
    HARDENING = "HARDENING"
    WAITING_USER = "WAITING_USER"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    SAFE_ABORT = "SAFE_ABORT"
    COMPLETE = "COMPLETE"


class SupervisorDecisionType(StrEnum):
    ADVANCE = "ADVANCE"
    FIX = "FIX"
    HARDEN = "HARDEN"
    STOP = "STOP"


@dataclass(frozen=True)
class SupervisorBudget:
    max_codex_restarts: int = 2
    max_resume_attempts: int = 1
    max_iteration_failures: int = 2
    idle_warning_seconds: float = 45.0
    idle_timeout_seconds: float = 120.0
    hard_timeout_seconds: float = 900.0
    poll_interval_seconds: float = 0.25
    exponential_backoff_seconds: float = 1.0
    max_iterations: int = 20
    # Long-run limits introduced in a38.  The a37 fields remain the public
    # compatibility surface for callers and persisted configurations.
    max_total_iterations: int | None = None
    max_total_runtime_seconds: float | None = None
    max_consecutive_failures: int | None = None
    max_model_fallbacks: int = 2
    max_tool_failures: int = 3
    max_idle_recoveries: int = 3
    max_artifact_growth_bytes: int = 512 * 1024 * 1024
    max_log_size_bytes: int = 5 * 1024 * 1024

    def validate(self) -> "SupervisorBudget":
        integer_values = (
            self.max_codex_restarts,
            self.max_resume_attempts,
            self.max_iteration_failures,
            self.max_iterations,
            self.max_model_fallbacks,
            self.max_tool_failures,
            self.max_idle_recoveries,
            self.max_artifact_growth_bytes,
            self.max_log_size_bytes,
        )
        if any(value < 0 for value in integer_values):
            raise ValueError("supervisor budgets cannot be negative")
        if self.max_iterations < 1:
            raise ValueError("max_iterations must be positive")
        if self.max_total_iterations is not None and self.max_total_iterations < 1:
            raise ValueError("max_total_iterations must be positive")
        if self.max_consecutive_failures is not None and self.max_consecutive_failures < 0:
            raise ValueError("max_consecutive_failures cannot be negative")
        if self.max_artifact_growth_bytes < 1 or self.max_log_size_bytes < 1:
            raise ValueError("storage budgets must be positive")
        float_values = (
            self.idle_warning_seconds,
            self.idle_timeout_seconds,
            self.hard_timeout_seconds,
            self.poll_interval_seconds,
            self.exponential_backoff_seconds,
        )
        if any(value <= 0 for value in float_values):
            raise ValueError("supervisor time budgets must be positive")
        if self.idle_warning_seconds >= self.idle_timeout_seconds:
            raise ValueError("idle warning must precede idle timeout")
        if self.idle_timeout_seconds > self.hard_timeout_seconds:
            raise ValueError("idle timeout cannot exceed hard timeout")
        return self

    @property
    def iteration_limit(self) -> int:
        return self.max_total_iterations or self.max_iterations

    @property
    def failure_limit(self) -> int:
        return self.max_consecutive_failures if self.max_consecutive_failures is not None else self.max_iteration_failures


@dataclass
class CodexRun:
    codex_run_id: str
    supervisor_iteration: int
    prompt_file: str
    prompt_hash: str
    workspace: str
    command: tuple[str, ...] = ()
    started_at: str = ""
    last_heartbeat: str = ""
    ended_at: str = ""
    pid: int | None = None
    session_id: str | None = None
    status: CodexRunStatus = CodexRunStatus.PENDING
    exit_code: int | None = None
    stdout_path: str = ""
    stderr_path: str = ""
    events_path: str = ""
    report_paths: tuple[str, ...] = ()
    artifact_paths: tuple[str, ...] = ()
    retry_count: int = 0
    resume_count: int = 0
    timeout: float = 0.0
    idle_timeout: float = 0.0
    result_summary: str = ""
    failure_reason: str = ""
    last_output: str = ""
    created_at: str = field(default_factory=utc_now)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        payload["command"] = list(self.command)
        payload["report_paths"] = list(self.report_paths)
        payload["artifact_paths"] = list(self.artifact_paths)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "CodexRun":
        required = ("codex_run_id", "supervisor_iteration", "prompt_file", "prompt_hash", "workspace")
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"CodexRun missing fields: {', '.join(missing)}")
        values = dict(payload)
        values["status"] = CodexRunStatus(str(values.get("status", CodexRunStatus.PENDING)))
        values["command"] = tuple(str(item) for item in values.get("command", ()))
        values["report_paths"] = tuple(str(item) for item in values.get("report_paths", ()))
        values["artifact_paths"] = tuple(str(item) for item in values.get("artifact_paths", ()))
        return cls(**values)

    def canonical_json(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class SupervisorDecision:
    iteration: int
    current_version: str
    decision: SupervisorDecisionType
    next_version: str
    next_milestone: str
    reasons: tuple[str, ...]
    blocking_issues: tuple[str, ...]
    required_tests: tuple[str, ...]
    prompt_file: str | None = None

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SupervisorDecision":
        required = (
            "iteration",
            "current_version",
            "decision",
            "next_version",
            "next_milestone",
            "reasons",
            "blocking_issues",
            "required_tests",
        )
        missing = [key for key in required if key not in payload]
        if missing:
            raise ValueError(f"decision missing fields: {', '.join(missing)}")
        iteration = int(payload["iteration"])
        if iteration < 1:
            raise ValueError("decision iteration must be positive")
        decision = SupervisorDecisionType(str(payload["decision"]).upper())
        def strings(name: str) -> tuple[str, ...]:
            value = payload[name]
            if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
                raise ValueError(f"decision field {name} must be a string list")
            return tuple(value)
        prompt = payload.get("prompt_file")
        if prompt is not None and not isinstance(prompt, str):
            raise ValueError("prompt_file must be a string or null")
        return cls(
            iteration=iteration,
            current_version=str(payload["current_version"]),
            decision=decision,
            next_version=str(payload["next_version"]),
            next_milestone=str(payload["next_milestone"]),
            reasons=strings("reasons"),
            blocking_issues=strings("blocking_issues"),
            required_tests=strings("required_tests"),
            prompt_file=prompt,
        )

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["decision"] = self.decision.value
        payload["reasons"] = list(self.reasons)
        payload["blocking_issues"] = list(self.blocking_issues)
        payload["required_tests"] = list(self.required_tests)
        return payload


@dataclass
class SupervisorLoopState:
    loop_id: str
    current_iteration: int = 0
    current_version: str = ""
    current_milestone: str = ""
    current_prompt: str = ""
    current_prompt_hash: str = ""
    current_run_id: str | None = None
    status: SupervisorLoopStatus = SupervisorLoopStatus.IDLE
    decision: SupervisorDecisionType | None = None
    last_report: str | None = None
    next_prompt: str | None = None
    retries: int = 0
    resume_count: int = 0
    restart_count: int = 0
    iteration_failures: int = 0
    started_at: str = ""
    updated_at: str = field(default_factory=utc_now)
    stop_requested: bool = False
    human_gate: str | None = None
    failure_reason: str = ""
    completed_prompt_hashes: tuple[str, ...] = ()
    prompt_runs: dict[str, str] = field(default_factory=dict)
    unattended: bool = False
    last_resource_sample: dict[str, Any] = field(default_factory=dict)
    budget_counters: dict[str, int] = field(default_factory=dict)
    recovery_reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        payload["decision"] = self.decision.value if self.decision is not None else None
        payload["completed_prompt_hashes"] = list(self.completed_prompt_hashes)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "SupervisorLoopState":
        values = dict(payload)
        values["status"] = SupervisorLoopStatus(str(values.get("status", SupervisorLoopStatus.IDLE)))
        decision = values.get("decision")
        values["decision"] = SupervisorDecisionType(str(decision)) if decision else None
        values["completed_prompt_hashes"] = tuple(str(item) for item in values.get("completed_prompt_hashes", ()))
        values["prompt_runs"] = {str(key): str(value) for key, value in values.get("prompt_runs", {}).items()}
        values["last_resource_sample"] = dict(values.get("last_resource_sample", {}))
        values["budget_counters"] = {str(key): int(value) for key, value in values.get("budget_counters", {}).items()}
        return cls(**values)

    def touch(self) -> None:
        self.updated_at = utc_now()


def hash_file(path: str | Path) -> str:
    """Hash a prompt or evidence file without retaining its contents."""
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
