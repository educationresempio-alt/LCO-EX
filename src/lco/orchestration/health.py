"""Pure provider health records and bounded availability aggregation."""
from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import Callable

from .contracts import ProviderCapabilityRecord


@dataclass(frozen=True)
class ProviderHealth:
    provider_id: str
    available: bool
    latency_ms: float | None
    reason: str


class ProviderHealthMonitor:
    def check(self, record: ProviderCapabilityRecord, probe: Callable[[], bool] | None = None) -> ProviderHealth:
        if not record.available:
            return ProviderHealth(record.provider_id, False, None, "capability marked unavailable")
        if probe is None:
            return ProviderHealth(record.provider_id, True, record.latency_ms, "capability report reused")
        started = monotonic()
        try:
            available = bool(probe())
        except Exception as exc:
            return ProviderHealth(record.provider_id, False, None, type(exc).__name__)
        return ProviderHealth(record.provider_id, available, round((monotonic() - started) * 1000, 2), "probe completed")
