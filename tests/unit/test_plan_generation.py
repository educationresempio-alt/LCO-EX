from pathlib import Path

from lco.ai import PlanGenerationRequest, StructuredPlanGenerator, create_safe_registry
from lco.knowledge import KnowledgeIndexLoader


class Provider:
    def __init__(self, text: str) -> None:
        self.text = text
    def generate(self, prompt: str) -> str:
        return self.text


def generator(tmp_path: Path, text: str) -> StructuredPlanGenerator:
    return StructuredPlanGenerator(Provider(text), create_safe_registry(tmp_path), KnowledgeIndexLoader(Path(__file__).parents[2]))


def test_valid_json_creates_draft_plan(tmp_path: Path) -> None:
    result = generator(tmp_path, '{"steps":[{"action":"show_status","parameters":{},"reason":"inspect","risk":"LOW","citations":["LCO-CH-6.2-GRAPH-001"]}]}').generate(PlanGenerationRequest("show status"))
    assert result.valid and result.plan is not None and result.plan.state.value == "DRAFT"


def test_invalid_unknown_and_step_limit_fallback(tmp_path: Path) -> None:
    assert generator(tmp_path, "not json").generate(PlanGenerationRequest("x")).fallback
    assert generator(tmp_path, '{"steps":[{"action":"delete","parameters":{},"reason":"bad"}]}').generate(PlanGenerationRequest("x")).plan is None
    text = '{"steps":[' + ','.join('{"action":"show_status","parameters":{},"reason":"x","citations":["LCO-CH-6.2-GRAPH-001"]}' for _ in range(3)) + ']}'
    assert generator(tmp_path, text).generate(PlanGenerationRequest("x", max_steps=2)).plan is None
