"""Passive health evaluation for normalized provider and executor records."""

from lco.core.exceptions import MonitorValidationError
from lco.core.monitor_models import ComponentKind, HealthRecord


class HealthMonitor:
    def evaluate(
        self,
        executor_health: list[HealthRecord],
        provider_health: list[HealthRecord],
    ) -> list[HealthRecord]:
        if any(item.component_kind is not ComponentKind.EXECUTOR for item in executor_health):
            raise MonitorValidationError("Executor health contains a non-executor component")
        if any(item.component_kind is not ComponentKind.PROVIDER for item in provider_health):
            raise MonitorValidationError("Provider health contains a non-provider component")
        identifiers = [item.component_id for item in [*executor_health, *provider_health]]
        if any(not identifier.strip() for identifier in identifiers):
            raise MonitorValidationError("Health component identifiers must not be blank")
        if len(identifiers) != len(set(identifiers)):
            raise MonitorValidationError("Health component identifiers must be unique")
        return [item.model_copy(deep=True) for item in [*executor_health, *provider_health]]
