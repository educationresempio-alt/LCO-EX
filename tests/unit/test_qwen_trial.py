import json

import pytest

from lco.agents import qwen_trial as trial


def test_handoff(tmp_path, monkeypatch):
    def generate(prompt):
        if "catalogs" in prompt:
            return '{"A":40,"B":30}', 10
        assert '"A": 42' in prompt and '"B": 45' in prompt
        return '{"winner":"A","total":42}', 12

    monkeypatch.setattr(trial, "infer_engine", lambda _: ("mock", generate))
    report = trial.run_trial(tmp_path / "test")
    assert report == json.loads((tmp_path / "test/report.json").read_bytes())
    assert len(report["runs"]) == 2


def test_wrong_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "infer_engine", lambda _: ("mock", lambda prompt: ("{}", 1)))
    with pytest.raises(ValueError, match="risultato inatteso"):
        trial.run_trial(tmp_path / "test")
    assert not (tmp_path / "test/report.json").exists()


def test_server_required(monkeypatch):
    monkeypatch.setattr(trial.OllamaProvider, "models", lambda self: [])
    with pytest.raises(RuntimeError, match="Ollama"):
        trial.infer_engine(True)



def test_ollama_json(monkeypatch):
    import io

    def request(req, timeout):
        if req.full_url.endswith("/api/tags"):
            return io.BytesIO(b'{"models":[{"name":"qwen3:8b"}]}')
        body = json.loads(req.data)
        assert body["think"] is False
        assert body["format"] == "json"
        return io.BytesIO(b'{"response":"{}","eval_count":2}')

    monkeypatch.setattr("lco.ai.provider.urlopen", request)
    engine, generate = trial.infer_engine(True)
    assert engine == "Ollama"
    assert generate("test") == ("{}", 2)
