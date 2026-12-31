"""Central, bounded product health checks."""
from __future__ import annotations

import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from enum import StrEnum

from lco.application.product_config import ProductSettings
from lco.providers.product import ProviderCatalog, ProviderState


class HealthLevel(StrEnum):
    OK = "OK"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass(frozen=True)
class HealthCheck:
    component: str
    level: HealthLevel
    detail: str
    latency_ms: float | None = None
    metadata: dict[str, object] | None = None

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["level"] = self.level.value
        return payload


class HealthCenter:
    def __init__(self, settings: ProductSettings, providers: ProviderCatalog) -> None:
        self.settings = settings
        self.providers = providers

    def check(self, *, run_inference: bool = False, browser_available: bool | None = None) -> tuple[HealthCheck, ...]:
        checks: list[HealthCheck] = []
        checks.append(HealthCheck("python", HealthLevel.OK, sys.version.split()[0], metadata={"executable": sys.executable}))
        checks.append(self._workspace())
        try:
            self.settings.validate()
            checks.append(HealthCheck("configuration", HealthLevel.OK, "configurazione valida"))
        except ValueError as exc:
            checks.append(HealthCheck("configuration", HealthLevel.ERROR, str(exc)))
        started = time.perf_counter()
        descriptors = self.providers.refresh(run_inference=run_inference)
        for descriptor in descriptors:
            level = HealthLevel.OK if descriptor.state is ProviderState.READY else HealthLevel.WARNING if descriptor.state is ProviderState.WARNING else HealthLevel.ERROR if descriptor.state is ProviderState.ERROR else HealthLevel.WARNING
            checks.append(HealthCheck(f"provider:{descriptor.provider_id}", level, descriptor.last_error or descriptor.state.value, descriptor.latency_ms, {"model": descriptor.default_model, "models": list(descriptor.models), "endpoint": descriptor.endpoint}))
        if browser_available is None:
            try:
                from lco.automation import ChromeCdpWorker

                ChromeCdpWorker.discover()
                browser_available = True
            except Exception:
                browser_available = False
        checks.append(HealthCheck("browser-cdp", HealthLevel.OK if browser_available else HealthLevel.WARNING, "eseguibile browser disponibile" if browser_available else "eseguibile browser non rilevato"))
        checks.append(HealthCheck("state-storage", HealthLevel.OK if self.settings.workspace.exists() else HealthLevel.ERROR, "storage accessibile" if self.settings.workspace.exists() else "workspace inesistente", round((time.perf_counter() - started) * 1000, 2)))
        return tuple(checks)

    def snapshot(self, *, run_inference: bool = False) -> dict[str, object]:
        checks = self.check(run_inference=run_inference)
        overall = HealthLevel.OK
        if any(item.level is HealthLevel.ERROR for item in checks):
            overall = HealthLevel.ERROR
        elif any(item.level is HealthLevel.WARNING for item in checks):
            overall = HealthLevel.WARNING
        return {"status": overall.value, "checks": [item.as_dict() for item in checks]}

    def _workspace(self) -> HealthCheck:
        started = time.perf_counter()
        try:
            self.settings.workspace.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix=".lco-health-", dir=self.settings.workspace, delete=True):
                pass
            return HealthCheck("workspace", HealthLevel.OK, "workspace leggibile e scrivibile", round((time.perf_counter() - started) * 1000, 2), {"path": str(self.settings.workspace)})
        except OSError as exc:
            return HealthCheck("workspace", HealthLevel.ERROR, str(exc), round((time.perf_counter() - started) * 1000, 2), {"path": str(self.settings.workspace)})


__all__ = ["HealthCenter", "HealthCheck", "HealthLevel"]
