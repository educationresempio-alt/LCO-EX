"""Deterministic plan scenarios plus an opt-in real Gemma smoke command."""
from __future__ import annotations

from pathlib import Path

import pytest

from lco.ai.actions import create_safe_registry
from lco.ai.plan_generation import PlanGenerationRequest, StructuredPlanGenerator
from lco.ai.provider import ProviderUnavailableError
from lco.ai.context import ContextEvidence, PlanGenerationTrace
from lco.knowledge import KnowledgeIndexLoader


class _Provider:
    def __init__(self, response: str | Exception) -> None:
        self.response = response

    def generate_structured(self, prompt: str) -> str:
        if isinstance(self.response, Exception):
            raise self.response
        return self.response

    def generate(self, prompt: str) -> str:
        return self.generate_structured(prompt)


def _generator(tmp_path: Path, response: str | Exception) -> StructuredPlanGenerator:
    generator = StructuredPlanGenerator(
        _Provider(response), create_safe_registry(tmp_path), KnowledgeIndexLoader(Path.cwd())
    )
    trace = PlanGenerationTrace(
        "status", (ContextEvidence("E1", "status", "local.md", "status"),), 1, False, True
    )
    generator.context_builder.build_with_expansion = lambda *args, **kwargs: (trace, None)  # type: ignore[method-assign]
    return generator


def test_gemma_plan_validates_parameters_and_keeps_draft(tmp_path: Path) -> None:
    response = '{"steps":[{"action":"show_status","parameters":{},"reason":"inspect","citations":["E1"]}]}'
    result = _generator(tmp_path, response).generate(PlanGenerationRequest("status"))
    assert result.valid and result.plan is not None and result.plan.state.value == "DRAFT"


@pytest.mark.parametrize(
    "response",
    [
        "not json",
        '{"steps":[{"action":"delete_everything","parameters":{},"reason":"x","citations":["E1"]}]}',
        '{"steps":[{"action":"create_folder","parameters":{"path":"..\\escape"},"reason":"x","citations":["E1"]}]}',
    ],
)
def test_gemma_plan_rejects_invalid_action_or_parameters(tmp_path: Path, response: str) -> None:
    result = _generator(tmp_path, response).generate(PlanGenerationRequest("status"))
    assert result.valid is False and result.plan is None


def test_gemma_plan_provider_failure_is_safe_fallback(tmp_path: Path) -> None:
    result = _generator(tmp_path, ProviderUnavailableError("offline")).generate(
        PlanGenerationRequest("status")
    )
    assert result.fallback is True and result.plan is None
