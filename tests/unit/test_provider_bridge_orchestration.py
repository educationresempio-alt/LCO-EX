from lco.orchestration import (
    AdapterRequest,
    CapabilityRegistry,
    CapabilityTier,
    LocalCloudRouter,
    ProviderCapabilityRecord,
    QualityRequirement,
)
from lco.orchestration.codex import CodexDryRunAdapter
from lco.orchestration.health import ProviderHealthMonitor


def test_capability_registry_and_minimum_sufficient_local_route() -> None:
    registry = CapabilityRegistry((
        ProviderCapabilityRecord("qwen-local", CapabilityTier.LOCAL_MEDIUM, ("analysis", "verification"), True),
        ProviderCapabilityRecord("codex-cli", CapabilityTier.CLIENT_STANDARD, ("coding",), True, True, 1.0),
    ))
    decision = LocalCloudRouter(registry).decide("analyze the repository")
    assert decision.provider_id == "qwen-local"
    assert decision.justification.required is False


def test_privacy_blocks_cloud_escalation_without_local_capability() -> None:
    registry = CapabilityRegistry((ProviderCapabilityRecord("codex-cli", CapabilityTier.CLIENT_STANDARD, ("coding",), True, True, 1.0),))
    decision = LocalCloudRouter(registry).decide("refactor a complex multi-file feature", QualityRequirement(privacy_required=True))
    assert decision.provider_id is None
    assert decision.justification.required is True
    assert decision.justification.approved is False


def test_codex_bridge_is_dry_run_only() -> None:
    adapter = CodexDryRunAdapter()
    result = adapter.execute_dry_run(AdapterRequest("r1", "preview task", 12, 2.0))
    assert result.status == "DRY_RUN"
    assert result.exit_code is None
    assert result.diff_summary == "no files changed"


def test_provider_health_is_bounded_and_deterministic() -> None:
    record = ProviderCapabilityRecord("qwen-local", CapabilityTier.LOCAL_SMALL, (), True)
    health = ProviderHealthMonitor().check(record, lambda: True)
    assert health.available is True
    assert health.reason == "probe completed"
