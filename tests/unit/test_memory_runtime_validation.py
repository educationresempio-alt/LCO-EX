import pytest

from lco.memory import (
    LearningTransitionContract,
    MemoryBaselineManifest,
    MemoryBaselineValidator,
    MemoryContractRegistry,
    MemoryContractRegistryRuntime,
    MemoryHandoffValidator,
)
from lco.memory.runtime_validation import MemoryHandoffError


def manifest() -> MemoryBaselineManifest:
    return MemoryBaselineManifest(
        baseline_id="b1",
        version="0.5",
        classification="MEMORY_BASELINE",
        test_count=10,
        executable_test_count=10,
        modules=("core",),
        contracts=("MemoryBaselineManifest",),
        schemas=("memory.v1",),
        events=("MemoryBaselineValidated",),
        policies=("DENY_BY_DEFAULT",),
        documentation=("README.md",),
    ).with_checksum()


def test_manifest_checksum_and_positive_validation() -> None:
    value = manifest()
    result = MemoryBaselineValidator().validate(value, required_version="0.5", supported_schemas=("memory.v1",))
    assert result.valid is True
    assert result.readiness_score == 100.0
    assert value.checksum == value.calculate_checksum()


def test_validator_rejects_corruption_and_schema_mismatch() -> None:
    value = manifest()
    corrupted = value.__class__(**{**value.__dict__, "checksum": "bad"})
    result = MemoryBaselineValidator().validate(corrupted, supported_schemas=("memory.v2",))
    assert result.valid is False
    assert "checksum is invalid" in result.errors
    assert "unsupported schema: memory.v1" in result.errors


def test_registry_round_trip_and_handoff_rules() -> None:
    registry = MemoryContractRegistry()
    runtime = MemoryContractRegistryRuntime()
    runtime.register(registry, "MemoryBaselineManifest", "9.9.1")
    restored = runtime.deserialize(runtime.serialize(registry))
    assert restored.version_of("MemoryBaselineManifest") == "9.9.1"
    handoff = LearningTransitionContract("9.9", "10", False, "future boundary")
    assert MemoryHandoffValidator().validate(handoff) == ()
    with pytest.raises(MemoryHandoffError):
        MemoryHandoffValidator().validate(LearningTransitionContract("9.9", "10", True, ""))
