"""Typed contracts for local intelligence resource governance."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class OperationalProfile(StrEnum):
    ECO = "ECO"
    BALANCED = "BALANCED"
    PERFORMANCE = "PERFORMANCE"
    MAXIMUM_QUALITY = "MAXIMUM_QUALITY"
    AUTONOMOUS_NIGHT = "AUTONOMOUS_NIGHT"


class ResourceValueKind(StrEnum):
    MEASURED = "MEASURED"
    ESTIMATED = "ESTIMATED"
    UNKNOWN = "UNKNOWN"


class LocalTaskKind(StrEnum):
    CLASSIFICATION = "CLASSIFICATION"
    GENERAL = "GENERAL"
    CODING = "CODING"
    DOCUMENT = "DOCUMENT"
    VISION = "VISION"
    TOOL_PLANNING = "TOOL_PLANNING"
    VERIFICATION = "VERIFICATION"


class QueueTaskState(StrEnum):
    PENDING = "PENDING"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"


class DeepRunState(StrEnum):
    CREATED = "CREATED"
    PLANNING = "PLANNING"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    CRITIQUING = "CRITIQUING"
    RETRYING = "RETRYING"
    VERIFIED_COMPLETE = "VERIFIED_COMPLETE"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True)
class ResourceReading:
    value: int | float | str | bool | None
    kind: ResourceValueKind = ResourceValueKind.UNKNOWN
    unit: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "kind": self.kind.value,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class GPUProfile:
    name: str = "unknown"
    driver: str = ""
    cuda_supported: bool | None = None
    vram_total_bytes: int | None = None
    vram_free_bytes: int | None = None
    vram_used_bytes: int | None = None
    utilization_percent: float | None = None
    temperature_celsius: float | None = None
    source: str = "unavailable"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LocalModelProfile:
    name: str
    size_bytes: int | None = None
    parameter_size: str = ""
    quantization: str = ""
    family: str = ""
    context_length: int | None = None
    capabilities: tuple[str, ...] = ()
    loaded: bool = False

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["capabilities"] = list(self.capabilities)
        return payload


@dataclass(frozen=True)
class AuthorizedNodeProfile:
    node_id: str
    endpoint: str
    authorized: bool
    available: bool
    latency_ms: float | None = None
    capabilities: tuple[str, ...] = ()
    tls: bool = False
    last_error: str = ""

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["capabilities"] = list(self.capabilities)
        return payload


@dataclass(frozen=True)
class HardwareProfile:
    schema_version: str
    captured_at: str
    platform: str
    cpu_name: str
    physical_cores: int | None
    logical_threads: int
    cpu_load_percent: float | None
    ram_total_bytes: int | None
    ram_available_bytes: int | None
    memory_pressure_percent: float | None
    disk_total_bytes: int
    disk_free_bytes: int
    disk_read_mbps: float | None = None
    disk_write_mbps: float | None = None
    gpus: tuple[GPUProfile, ...] = ()
    ollama_version: str = ""
    ollama_available: bool = False
    ollama_latency_ms: float | None = None
    models: tuple[LocalModelProfile, ...] = ()
    nodes: tuple[AuthorizedNodeProfile, ...] = ()
    recommended_workers: int = 1
    warnings: tuple[str, ...] = ()
    ollama_backend: str = "UNKNOWN"
    ollama_size_vram_bytes: int = 0
    ollama_loaded_model: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "gpus": [item.as_dict() for item in self.gpus],
            "models": [item.as_dict() for item in self.models],
            "nodes": [item.as_dict() for item in self.nodes],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class TaskResourceDemand:
    task_kind: LocalTaskKind = LocalTaskKind.GENERAL
    complexity: int = 1
    input_characters: int = 0
    file_count: int = 0
    structured_output: bool = True
    vision_required: bool = False
    expected_output_tokens: int = 1024

    def validate(self) -> "TaskResourceDemand":
        if not 1 <= self.complexity <= 5:
            raise ValueError("complexity must be between 1 and 5")
        if min(
            self.input_characters,
            self.file_count,
            self.expected_output_tokens,
        ) < 0:
            raise ValueError("task resource demand cannot contain negative values")
        return self


@dataclass(frozen=True)
class OllamaRuntimeOptions:
    num_ctx: int
    num_predict: int
    num_thread: int
    num_batch: int
    num_gpu: int
    temperature: float
    top_p: float
    top_k: int
    repeat_penalty: float
    seed: int | None
    keep_alive: str
    timeout_seconds: float
    parallel_workers: int
    structured_output: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def provider_options(self) -> dict[str, int | float]:
        values: dict[str, int | float] = {
            "num_ctx": self.num_ctx,
            "num_predict": self.num_predict,
            "num_thread": self.num_thread,
            "num_batch": self.num_batch,
            "num_gpu": self.num_gpu,
            "temperature": self.temperature,
            "top_p": self.top_p,
            "top_k": self.top_k,
            "repeat_penalty": self.repeat_penalty,
        }
        if self.seed is not None:
            values["seed"] = self.seed
        return values


@dataclass(frozen=True)
class ModelScore:
    model: str
    score: float
    reasons: tuple[str, ...]
    compatible: bool = True

    def as_dict(self, *, reveal_model: bool = False) -> dict[str, Any]:
        return {
            "model": self.model if reveal_model else "LCO AI",
            "score": round(self.score, 4),
            "reasons": list(self.reasons),
            "compatible": self.compatible,
        }


@dataclass(frozen=True)
class ModelRoutingDecision:
    selected_model: str
    task_kind: LocalTaskKind
    profile: OperationalProfile
    options: OllamaRuntimeOptions
    candidates: tuple[ModelScore, ...]
    reason: str
    fallback_models: tuple[str, ...] = ()

    def as_dict(self, *, technical: bool = False) -> dict[str, Any]:
        return {
            "model": self.selected_model if technical else "LCO AI",
            "task_kind": self.task_kind.value,
            "quality": (
                "massima"
                if self.profile is OperationalProfile.MAXIMUM_QUALITY
                else "normale"
            ),
            "profile": self.profile.value if technical else None,
            "options": self.options.as_dict() if technical else None,
            "candidates": [
                item.as_dict(reveal_model=technical) for item in self.candidates
            ],
            "reason": self.reason,
            "fallback_models": list(self.fallback_models) if technical else [],
        }


@dataclass(frozen=True)
class AcceptanceContract:
    objective: str
    criteria: tuple[str, ...]
    required_evidence: tuple[str, ...]
    max_attempts: int = 3

    def validate(self) -> "AcceptanceContract":
        if not self.objective.strip() or not self.criteria:
            raise ValueError("acceptance contract requires objective and criteria")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        return self


@dataclass
class DeepRunRecord:
    run_id: str
    objective: str
    profile: OperationalProfile
    state: DeepRunState
    acceptance: AcceptanceContract
    model_alias: str = "LCO AI"
    current_role: str = ""
    attempt: int = 0
    evidence: list[str] = field(default_factory=list)
    outputs: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    started_at: str = ""
    updated_at: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "profile": self.profile.value,
            "state": self.state.value,
            "acceptance": asdict(self.acceptance),
        }
