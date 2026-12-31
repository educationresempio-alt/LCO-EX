"""Typed, non-operational contracts for official provider adapters."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Protocol


class CapabilityTier(str, Enum):
    LOCAL_SMALL = "LOCAL_SMALL"
    LOCAL_MEDIUM = "LOCAL_MEDIUM"
    LOCAL_LARGE = "LOCAL_LARGE"
    CLIENT_STANDARD = "CLIENT_STANDARD"
    CLIENT_PREMIUM = "CLIENT_PREMIUM"


@dataclass(frozen=True)
class ProviderCapabilityRecord:
    provider_id: str
    tier: CapabilityTier
    capabilities: tuple[str, ...] = ()
    available: bool = False
    authenticated: bool | None = None
    estimated_cost: float = 0.0
    max_context: int = 0
    latency_ms: float | None = None


@dataclass(frozen=True)
class AdapterRequest:
    request_id: str
    prompt_preview: str
    context_chars: int
    timeout_seconds: float
    consent_required: bool = True

    def validate(self) -> "AdapterRequest":
        if not self.request_id or not self.prompt_preview.strip():
            raise ValueError("request_id and prompt_preview are required")
        if self.context_chars < 0 or self.timeout_seconds <= 0:
            raise ValueError("invalid request limits")
        return self


@dataclass(frozen=True)
class AdapterResult:
    request_id: str
    status: str
    output_preview: str = ""
    exit_code: int | None = None
    cancelled: bool = False
    diff_summary: str = ""
    audit_metadata: dict[str, str] = field(default_factory=dict)


class OfficialClientAdapter(Protocol):
    provider_id: str

    def preflight(self) -> ProviderCapabilityRecord: ...
    def preview(self, request: AdapterRequest) -> AdapterRequest: ...
    def execute_dry_run(self, request: AdapterRequest) -> AdapterResult: ...


class CapabilityRegistry:
    """Versioned in-memory registry; no credential or network access."""

    schema_version = "lco.capabilities.v1"

    def __init__(self, records: tuple[ProviderCapabilityRecord, ...] = ()) -> None:
        self._records: dict[str, ProviderCapabilityRecord] = {}
        for record in records:
            self.register(record)

    def register(self, record: ProviderCapabilityRecord) -> None:
        if not record.provider_id.strip():
            raise ValueError("provider_id is required")
        self._records[record.provider_id] = record

    def get(self, provider_id: str) -> ProviderCapabilityRecord | None:
        return self._records.get(provider_id)

    def records(self) -> tuple[ProviderCapabilityRecord, ...]:
        return tuple(self._records[key] for key in sorted(self._records))

    def as_dict(self) -> dict[str, object]:
        return {"schema": self.schema_version, "records": [asdict(item) | {"tier": item.tier.value} for item in self.records()]}
