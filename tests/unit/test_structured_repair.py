from pathlib import Path
import json
from unittest.mock import patch

from lco.ai import PlanGenerationRequest, StructuredPlanGenerator, create_safe_registry
from lco.knowledge import KnowledgeIndexLoader
from lco.ai import OllamaProvider, OllamaProviderConfig
from lco.ai.catalog import ActionPromptBuilder


VALID = '{"steps":[{"action":"show_status","parameters":{},"reason":"inspect","citations":["LCO-CH-6.2-GRAPH-001"]}]}'


class SequenceProvider:
    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.calls = 0

    def generate(self, _prompt: str) -> str:
        self.calls += 1
        return self.responses.pop(0)


def make(tmp_path: Path, *responses: str) -> tuple[StructuredPlanGenerator, SequenceProvider]:
    provider = SequenceProvider(*responses)
    generator = StructuredPlanGenerator(provider, create_safe_registry(tmp_path), KnowledgeIndexLoader(Path(__file__).parents[2]))
    return generator, provider


def test_malformed_json_is_repaired_once(tmp_path: Path) -> None:
    generator, provider = make(tmp_path, "{bad", VALID)
    result = generator.generate(PlanGenerationRequest("show status"))
    assert result.valid and result.repair_attempted and result.validation_report is not None
    assert result.validation_report.repaired and provider.calls == 2
    assert generator.metrics == {"valid": 0, "repaired": 1, "rejected": 0}


def test_second_invalid_output_is_rejected_without_loop(tmp_path: Path) -> None:
    generator, provider = make(tmp_path, "{bad", "still bad")
    result = generator.generate(PlanGenerationRequest("show status"))
    assert not result.valid and result.plan is None and result.repair_attempted and provider.calls == 2
    assert result.validation_report and "json" in result.validation_report.error_kinds


def test_alias_is_allowed_but_unknown_action_is_rejected(tmp_path: Path) -> None:
    generator, _ = make(tmp_path, VALID.replace("show_status", "get_status"))
    assert generator.generate(PlanGenerationRequest("show status")).valid
    generator, _ = make(tmp_path, VALID.replace("show_status", "delete_everything"))
    result = generator.generate(PlanGenerationRequest("show status"))
    assert not result.valid and result.validation_report and "action" in result.validation_report.error_kinds


def test_missing_parameters_and_citations_are_rejected(tmp_path: Path) -> None:
    missing = '{"steps":[{"action":"create_folder","reason":"create","citations":["LCO-CH-6.2-GRAPH-001"]}]}'
    generator, _ = make(tmp_path, missing)
    result = generator.generate(PlanGenerationRequest("show status"))
    assert not result.valid and result.validation_report and "parameters" in result.validation_report.error_kinds


def test_provider_offline_is_safe_rejection(tmp_path: Path) -> None:
    generator = StructuredPlanGenerator(None, create_safe_registry(tmp_path), KnowledgeIndexLoader(Path(__file__).parents[2]))
    result = generator.generate(PlanGenerationRequest("show status"))
    assert not result.valid and result.fallback and result.plan is None


def test_prompt_is_minimal_and_json_only() -> None:
    prompt = ActionPromptBuilder().build("show status", "E1: status")
    assert "ONLY JSON" in prompt and "NO markdown" in prompt and "Example valid JSON" in prompt
    assert "delete" not in prompt


def test_markdown_and_partial_json_are_rejected(tmp_path: Path) -> None:
    generator, _ = make(tmp_path, "```json\n" + VALID + "\n```", "still markdown")
    assert not generator.generate(PlanGenerationRequest("show status")).valid
    for text in ('{"steps":[{"action":"show_status"}]}',):
        generator, _ = make(tmp_path, text)
        result = generator.generate(PlanGenerationRequest("show status"))
        assert not result.valid


def test_ollama_structured_request_sets_json_format() -> None:
    class Response:
        def __enter__(self): return self
        def __exit__(self, *_args): return None
        def read(self): return b'{"response":"{}"}'
    with patch("lco.ai.provider.urlopen", return_value=Response()) as opened:
        OllamaProvider(OllamaProviderConfig("http://localhost:11434", "qwen", 1, 0)).generate_structured("x")
        payload = json.loads(opened.call_args.args[0].data.decode("utf-8"))
    assert payload["format"] == "json" and payload["options"]["temperature"] == 0.1
