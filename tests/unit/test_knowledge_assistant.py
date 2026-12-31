from pathlib import Path

from lco.ai import KnowledgeAssistant, OllamaProvider, OllamaProviderConfig, ProviderUnavailableError
from lco.knowledge import KnowledgeIndexLoader


ROOT = Path(__file__).parents[2]


class FakeProvider:
    def generate(self, prompt: str) -> str:
        assert "local KB context" in prompt
        return "grounded answer"


def test_assistant_uses_kb_and_citations() -> None:
    answer = KnowledgeAssistant(KnowledgeIndexLoader(ROOT), FakeProvider()).ask("memory")
    assert answer.provider == "ollama"
    assert answer.fallback is False
    assert answer.citations


def test_assistant_fallback() -> None:
    class Down:
        def generate(self, prompt: str) -> str:
            raise ProviderUnavailableError("offline")
    answer = KnowledgeAssistant(KnowledgeIndexLoader(ROOT), Down()).ask("memory")
    assert answer.fallback is True
    assert answer.provider == "local-kb"


def test_provider_configuration_and_safety() -> None:
    config = OllamaProviderConfig("http://127.0.0.1:11434", "qwen3-coder:30b", retries=0)
    assert OllamaProvider(config).config.model == "qwen3-coder:30b"


def test_provider_defaults_to_local_gemma_when_unconfigured(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("LCO_OLLAMA_ENDPOINT", raising=False)
    monkeypatch.delenv("LCO_OLLAMA_MODEL", raising=False)
    monkeypatch.setenv("LCO_CONFIG_PATH", str(tmp_path / "missing-config.json"))
    config = OllamaProviderConfig.from_env()
    assert config.endpoint == "http://localhost:11434"
    assert config.model == "gemma3:12b"
