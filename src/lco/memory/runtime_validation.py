"""Deterministic runtime validation for the 9.9 closure contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .closure_contracts import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryClosureError,
    MemoryContractError,
    MemoryContractRegistry,
    MemoryHandoffError,
)


class MemoryChecksumError(MemoryClosureError):
    """Raised when a manifest checksum does not match its canonical payload."""


class MemorySchemaCompatibilityError(MemoryClosureError):
    """Raised when a persisted schema is outside the supported set."""


@dataclass(frozen=True)
class MemoryValidationResult:
    valid: bool
    errors: tuple[str, ...] = ()
    readiness_score: float = 0.0


class MemoryBaselineValidator:
    """Validate the manifest contract without touching the filesystem or Git."""

    def validate(
        self,
        baseline: MemoryBaselineManifest,
        *,
        required_version: str | None = None,
        supported_schemas: Iterable[str] = (),
    ) -> MemoryValidationResult:
        errors: list[str] = []
        if not baseline.baseline_id.strip():
            errors.append("baseline_id is required")
        if not baseline.version.strip():
            errors.append("version is required")
        if required_version and baseline.version != required_version:
            errors.append("version is incompatible")
        if baseline.test_count < 0 or baseline.executable_test_count < 0:
            errors.append("test counts must be non-negative")
        if baseline.executable_test_count > baseline.test_count:
            errors.append("executable tests exceed total tests")
        if not baseline.modules:
            errors.append("modules are missing")
        if not baseline.contracts:
            errors.append("contracts are missing")
        if not baseline.events:
            errors.append("events are missing")
        if not baseline.policies:
            errors.append("policies are missing")
        if not baseline.documentation:
            errors.append("documentation is missing")
        if supported_schemas:
            errors.extend(self.schema_errors(baseline, supported_schemas))
        if not baseline.checksum_valid():
            errors.append("checksum is invalid")
        return MemoryValidationResult(
            valid=not errors,
            errors=tuple(errors),
            readiness_score=self.readiness_score(baseline, errors),
        )

    @staticmethod
    def schema_errors(baseline: MemoryBaselineManifest, supported: Iterable[str]) -> tuple[str, ...]:
        allowed = set(supported)
        return tuple(f"unsupported schema: {schema}" for schema in baseline.schemas if schema not in allowed)

    @staticmethod
    def readiness_score(baseline: MemoryBaselineManifest, errors: Sequence[str] = ()) -> float:
        checks = (
            bool(baseline.baseline_id.strip()),
            bool(baseline.version.strip()),
            bool(baseline.modules),
            bool(baseline.contracts),
            bool(baseline.events),
            bool(baseline.policies),
            bool(baseline.documentation),
            baseline.executable_test_count <= baseline.test_count,
            baseline.checksum_valid(),
        )
        score = 100.0 * sum(checks) / len(checks)
        return round(max(0.0, score - min(len(errors), len(checks)) * (100.0 / len(checks))), 2)


class MemoryContractRegistryRuntime:
    """Serializable registry operations layered over the WU-22A DTO."""

    def register(self, registry: MemoryContractRegistry, name: str, version: str, category: str = "contracts") -> None:
        buckets = registry.as_dict()
        if category not in buckets:
            raise MemoryContractError(f"unknown registry category: {category}")
        target = getattr(registry, category)
        if name in target:
            raise MemoryContractError(f"contract already registered: {name}")
        if not name.strip() or not version.strip():
            raise MemoryContractError("contract name and version are required")
        target[name] = version

    @staticmethod
    def serialize(registry: MemoryContractRegistry) -> dict[str, dict[str, str]]:
        return registry.as_dict()

    @staticmethod
    def deserialize(payload: dict[str, dict[str, str]]) -> MemoryContractRegistry:
        expected = set(MemoryContractRegistry().as_dict())
        if set(payload) != expected:
            raise MemoryContractError("registry categories are incompatible")
        return MemoryContractRegistry(**{key: dict(value) for key, value in payload.items()})

    @staticmethod
    def validate(registry: MemoryContractRegistry) -> tuple[str, ...]:
        errors: list[str] = []
        for category, values in registry.as_dict().items():
            for name, version in values.items():
                if not name.strip() or not version.strip():
                    errors.append(f"invalid {category} entry")
        return tuple(errors)


class MemoryHandoffValidator:
    """Validate the explicit, non-executing boundary to a future chapter."""

    def validate(self, handoff: LearningTransitionContract) -> tuple[str, ...]:
        errors: list[str] = []
        if not handoff.source_chapter.strip() or not handoff.target_chapter.strip():
            errors.append("source and target chapters are required")
        if handoff.allowed and not handoff.prerequisites:
            errors.append("an allowed handoff requires explicit prerequisites")
        if handoff.allowed and not handoff.reason.strip():
            errors.append("an allowed handoff requires a reason")
        if errors:
            raise MemoryHandoffError("; ".join(errors))
        return ()
