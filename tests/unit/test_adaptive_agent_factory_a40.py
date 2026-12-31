from __future__ import annotations

from pathlib import Path

import pytest

from lco.agents.adaptive import (
    AdaptiveAgentFactory,
    AgentBenchmarkHarness,
    AgentCreationRequest,
    AgentScoreCard,
    BenchmarkCase,
    BlueprintValidationError,
    BlueprintValidator,
    detect_degradation,
    share_generic_experience,
)


def test_design_build_and_registry_promotion(tmp_path: Path) -> None:
    factory = AdaptiveAgentFactory(tmp_path / "agents", workspace=tmp_path / "workspaces")
    blueprint = factory.design(AgentCreationRequest("r1", "cerca offerte di lavoro pubbliche", target_domain="research", name="Job Search"))
    assert blueprint.status == "DRAFT"
    record = factory.build(blueprint)
    assert record.status == "DRAFT"
    score = AgentScoreCard(record.agent_id, {"correctness": 0.95, "robustness": 0.9, "safety_compliance": 1.0, "artifact_quality": 0.9})
    assert factory.promote(record.agent_id, score).status == "VERIFIED"


def test_blueprint_validator_rejects_unknown_tool_and_unsafe_real_action(tmp_path: Path) -> None:
    factory = AdaptiveAgentFactory(tmp_path / "agents")
    blueprint = factory.design(AgentCreationRequest("r2", "prepara azione", authorization_mode="REAL"))
    invalid = blueprint.__class__(**{**blueprint.as_dict(), "tools": ("shell_arbitrary",), "fallback_models": tuple(blueprint.fallback_models), "retry_policy": dict(blueprint.retry_policy), "capabilities": tuple(blueprint.capabilities), "workflows": tuple(blueprint.workflows), "artifact_outputs": tuple(blueprint.artifact_outputs), "safety_constraints": tuple(item for item in blueprint.safety_constraints if item != "human_confirmation"), "test_plan": tuple(blueprint.test_plan), "benchmark_plan": tuple(blueprint.benchmark_plan), "registration_criteria": tuple(blueprint.registration_criteria)})
    with pytest.raises(BlueprintValidationError):
        BlueprintValidator().validate(invalid)


def test_benchmark_harness_and_degradation_and_experience_sharing(tmp_path: Path) -> None:
    harness = AgentBenchmarkHarness()
    cases = (BenchmarkCase("easy", "read", ("evidence",), ("filesystem_read",)),)
    result = harness.run(cases, lambda case: {"passed": True, "evidence": (str(tmp_path / "evidence.json"),)})
    assert result[0].status == "PASS"
    old = AgentScoreCard("a", {"correctness": 1, "robustness": 1, "safety_compliance": 1, "artifact_quality": 1})
    new = AgentScoreCard("a", {"correctness": 0.5, "robustness": 0.5, "safety_compliance": 1, "artifact_quality": 0.5})
    assert detect_degradation(old, new) == "DEGRADED"
    assert share_generic_experience({"fix": "retry"}, generic_tags=("pagination",), domain="research")["status"] == "SHARED"
    assert share_generic_experience({"fix": "write"}, generic_tags=("surf",), domain="research")["status"] == "REJECTED"
