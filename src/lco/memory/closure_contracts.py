"""Public, side-effect-free contracts for Memory Engine final closure.

This module deliberately contains models and protocols only.  Validation,
finalization, persistence and release-tag execution belong to WU-22B onward.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import hashlib
import json
from dataclasses import replace
from typing import Mapping, Protocol, Sequence


class MemoryClosureState(StrEnum):
    DISCOVERED = "DISCOVERED"
    VALIDATED = "VALIDATED"
    READY = "READY"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class MemoryClosureEventType(StrEnum):
    CHAPTER_CLOSURE_STARTED = "MemoryChapterClosureStarted"
    BASELINE_VALIDATION_STARTED = "MemoryBaselineValidationStarted"
    BASELINE_VALIDATED = "MemoryBaselineValidated"
    CONTRACT_REGISTRY_CREATED = "MemoryContractRegistryCreated"
    LEARNING_TRANSITION_CREATED = "LearningTransitionContractCreated"
    BASELINE_MANIFEST_CREATED = "MemoryBaselineManifestCreated"
    CHAPTER_SUMMARY_CREATED = "MemoryChapterSummaryCreated"
    CLOSURE_REPORT_CREATED = "MemoryClosureReportCreated"
    CHAPTER_CLOSED = "MemoryChapterClosed"
    CHAPTER_CLOSURE_FAILED = "MemoryChapterClosureFailed"
    FINALIZATION_STARTED = "MemoryFinalizationStarted"
    CONTRACTS_REGISTERED = "MemoryContractsRegistered"
    HANDOFF_VALIDATED = "MemoryHandoffValidated"
    SUMMARY_GENERATED = "MemoryChapterSummaryGenerated"
    REPORT_GENERATED = "MemoryClosureReportGenerated"
    RELEASE_READY = "MemoryReleaseReady"
    FINALIZATION_COMPLETED = "MemoryFinalizationCompleted"
    FINALIZATION_FAILED = "MemoryFinalizationFailed"


class MemoryClosureError(Exception):
    """Base error for contract-level closure operations."""


class MemoryBaselineError(MemoryClosureError):
    """Raised when a baseline manifest cannot be accepted."""


class MemoryContractError(MemoryClosureError):
    """Raised for duplicate or invalid contract registry entries."""


class MemoryHandoffError(MemoryClosureError):
    """Raised when a chapter handoff is not acceptable."""


class MemoryClosureMetric(StrEnum):
    TOTAL_MODULES = "total_modules"
    TOTAL_CONTRACTS = "total_contracts"
    TOTAL_EVENTS = "total_events"
    TOTAL_POLICIES = "total_policies"
    TOTAL_SCHEMAS = "total_schemas"
    TOTAL_TESTS = "total_tests"
    PASSED_TESTS = "passed_tests"
    FAILED_TESTS = "failed_tests"
    BENCHMARK_COUNT = "benchmark_count"
    DOCUMENTATION_FILES = "documentation_files"
    KNOWN_LIMITATIONS = "known_limitations_count"
    CLOSURE_DURATION_MS = "closure_duration_ms"
    READINESS_SCORE = "readiness_score"


@dataclass(frozen=True)
class MemoryBaselineManifest:
    baseline_id: str
    version: str
    classification: str
    test_count: int
    executable_test_count: int
    branch: str = ""
    commit: str = ""
    modules: tuple[str, ...] = ()
    contracts: tuple[str, ...] = ()
    schemas: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    policies: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    benchmarks: Mapping[str, float] = field(default_factory=dict)
    documentation: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()
    excluded_tests: tuple[str, ...] = ()
    artifacts: tuple[str, ...] = ()
    checksum: str = ""
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def canonical_payload(self) -> dict[str, object]:
        value = {
            key: item
            for key, item in self.__dict__.items()
            if key != "checksum"
        }
        value["generated_at"] = self.generated_at.isoformat()
        value["benchmarks"] = dict(sorted(self.benchmarks.items()))
        return value

    def calculate_checksum(self) -> str:
        encoded = json.dumps(self.canonical_payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def with_checksum(self) -> "MemoryBaselineManifest":
        return replace(self, checksum=self.calculate_checksum())

    def checksum_valid(self) -> bool:
        return bool(self.checksum) and self.checksum == self.calculate_checksum()


@dataclass(frozen=True)
class MemoryChapterSummary:
    chapter_id: str
    version: str
    state: MemoryClosureState
    completed_components: tuple[str, ...] = ()
    missing_components: tuple[str, ...] = ()
    blockers: tuple[str, ...] = ()
    objectives_achieved: tuple[str, ...] = ()
    primary_metrics: Mapping[str, float] = field(default_factory=dict)
    benchmarks: Mapping[str, float] = field(default_factory=dict)
    technical_debt: tuple[str, ...] = ()
    known_limitations: tuple[str, ...] = ()
    chapter_10_prerequisites: tuple[str, ...] = ()
    tests_passed: int = 0
    tests_total: int = 0
    tests_failed: int = 0
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class MemoryClosureStatistics:
    total_components: int = 0
    completed_components: int = 0
    blocked_components: int = 0
    tests_passed: int = 0
    tests_failed: int = 0
    validation_errors: int = 0
    events_emitted: int = 0
    total_modules: int = 0
    total_contracts: int = 0
    total_events: int = 0
    total_policies: int = 0
    total_schemas: int = 0
    total_tests: int = 0
    benchmark_count: int = 0
    documentation_files: int = 0
    known_limitations_count: int = 0
    closure_duration_ms: float = 0.0
    readiness_score: float = 0.0


@dataclass(frozen=True)
class LearningTransitionContract:
    """Explicit handoff boundary; it does not implement Learning Engine."""

    source_chapter: str
    target_chapter: str
    allowed: bool
    reason: str
    prerequisites: tuple[str, ...] = ()


@dataclass(frozen=True)
class MemoryClosureReport:
    summary: MemoryChapterSummary
    baseline: MemoryBaselineManifest
    statistics: MemoryClosureStatistics
    release_ready: bool
    verification_results: Mapping[str, str] = field(default_factory=dict)
    frozen_contracts: tuple[str, ...] = ()
    updated_documents: tuple[str, ...] = ()
    baseline_created: bool = False
    git_state: str = "UNAVAILABLE"
    handoff_ready: bool = False
    recommendations: tuple[str, ...] = ()
    residual_issues: tuple[str, ...] = ()
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def canonical_payload(self) -> dict[str, object]:
        return {
            "summary": self.summary.__dict__,
            "baseline": self.baseline.__dict__,
            "statistics": self.statistics.__dict__,
            "release_ready": self.release_ready,
            "verification_results": dict(sorted(self.verification_results.items())),
            "frozen_contracts": self.frozen_contracts,
            "updated_documents": self.updated_documents,
            "baseline_created": self.baseline_created,
            "git_state": self.git_state,
            "handoff_ready": self.handoff_ready,
            "recommendations": self.recommendations,
            "residual_issues": self.residual_issues,
            "generated_at": self.generated_at.isoformat(),
        }

    def checksum(self) -> str:
        encoded = json.dumps(self.canonical_payload(), default=str, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class MemoryClosureEvent:
    event_type: MemoryClosureEventType
    chapter_id: str = "9.9"
    correlation_id: str = ""
    payload: Mapping[str, object] = field(default_factory=dict)
    occurred_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class MemoryClosureLogEntry:
    closure_id: str
    baseline_id: str
    chapter: str
    version: str
    validation_step: str
    duration_ms: float
    result: str
    warning_count: int = 0
    error_count: int = 0
    correlation_id: str = ""


@dataclass
class MemoryContractRegistry:
    """Deterministic registry of names and versions, without execution logic."""

    contracts: dict[str, str] = field(default_factory=dict)
    dtos: dict[str, str] = field(default_factory=dict)
    events: dict[str, str] = field(default_factory=dict)
    exceptions: dict[str, str] = field(default_factory=dict)
    policies: dict[str, str] = field(default_factory=dict)
    schemas: dict[str, str] = field(default_factory=dict)
    protocols: dict[str, str] = field(default_factory=dict)
    capabilities: dict[str, str] = field(default_factory=dict)

    def register(self, name: str, version: str) -> None:
        if not name.strip() or not version.strip():
            raise MemoryContractError("contract name and version are required")
        if name in self.contracts:
            raise MemoryContractError(f"contract already registered: {name}")
        self.contracts[name] = version

    def version_of(self, name: str) -> str | None:
        return self.contracts.get(name)

    def as_dict(self) -> dict[str, dict[str, str]]:
        return {
            "contracts": dict(self.contracts),
            "dtos": dict(self.dtos),
            "events": dict(self.events),
            "exceptions": dict(self.exceptions),
            "policies": dict(self.policies),
            "schemas": dict(self.schemas),
            "protocols": dict(self.protocols),
            "capabilities": dict(self.capabilities),
        }


class MemoryChapterFinalizer(Protocol):
    def finalize(
        self,
        summary: MemoryChapterSummary,
        baseline: MemoryBaselineManifest,
    ) -> MemoryClosureReport: ...


class MemoryBaselineValidator(Protocol):
    def validate(self, baseline: MemoryBaselineManifest) -> Sequence[str]: ...


class MemoryHandoffValidator(Protocol):
    def validate(self, handoff: LearningTransitionContract) -> Sequence[str]: ...


class MemoryReleaseTagPlanner(Protocol):
    def plan(self, baseline: MemoryBaselineManifest) -> str: ...
