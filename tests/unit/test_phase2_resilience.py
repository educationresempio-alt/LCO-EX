from pathlib import Path

import pytest

from lco.ai import KnowledgeAssistant, OllamaProvider, OllamaProviderConfig, ProviderUnavailableError
from lco.knowledge import KnowledgeIndexLoader


class _Response:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.payload


def test_ollama_retries_then_returns_response(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0

    def fake_urlopen(*_args: object, **_kwargs: object) -> _Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("temporary offline")
        return _Response(b'{"response":"ok"}')

    monkeypatch.setattr("lco.ai.provider.urlopen", fake_urlopen)
    provider = OllamaProvider(OllamaProviderConfig("http://localhost:11434", "gemma3:12b", retries=1))
    assert provider.generate("hello") == "ok"
    assert attempts == 2


def test_assistant_fallback_is_explicit_when_provider_fails() -> None:
    class Down:
        def generate(self, _prompt: str) -> str:
            raise ProviderUnavailableError("offline")

    answer = KnowledgeAssistant(KnowledgeIndexLoader(Path(__file__).parents[2]), Down()).ask("memory")
    assert answer.fallback is True
    assert answer.provider == "local-kb"
    assert answer.answer
