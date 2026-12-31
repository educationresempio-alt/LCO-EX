from __future__ import annotations

import json
import shutil
import pytest
from pathlib import Path

from lco.agents.registry import AgentRecord, AgentRegistry
from lco.coding.provider import AutoCodingProvider, CodingResult, QwenCodeProvider
from lco.openclaw.capabilities import OpenClawCapabilityRouter
from lco.ai.actions import create_safe_registry


def test_registry_save_discover_and_external_registration(tmp_path: Path) -> None:
    root = tmp_path / "agents"
    registry = AgentRegistry(tmp_path / "registry.json", (root,))
    record = registry.save(AgentRecord("demo-agent", "Demo", description="safe demo"))
    assert registry.get(record.agent_id).name == "Demo"
    manifest = root / "discovered" / "manifest.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"agent_id": "discovered", "name": "Discovered", "runtime_type": "assistant"}), encoding="utf-8")
    assert [item.agent_id for item in registry.discover()] == ["discovered"]
    external = registry.register_external(agent_id="ifep-surf", name="IFEP SURF", path=tmp_path / "external")
    assert external.runtime_type == "external_managed"


def test_relative_action_path_is_resolved_in_workspace(tmp_path: Path) -> None:
    registry = create_safe_registry(tmp_path)
    resolved = registry.validate_path("created-by-agent")
    assert resolved == (tmp_path / "created-by-agent").resolve()


def test_qwen_provider_uses_configured_local_provider_without_credentials(tmp_path: Path) -> None:
    executable = shutil.which("qwen.cmd") or shutil.which("qwen")
    if not executable:
        pytest.skip("Qwen Code CLI non installato")
    provider = QwenCodeProvider(executable)
    status = provider.availability()
    assert status["version"]
    result = provider.run("Answer READY only; do not modify files.", tmp_path, timeout_seconds=90)
    assert result.success
    assert "READY" in result.stdout
    assert result.modified_files == ()
    assert result.transient_files


def test_structured_edit_fallback_requires_exact_authorized_tool(monkeypatch, tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")

    class Response:
        def __enter__(self) -> "Response":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "function": {
                                            "name": "edit",
                                            "arguments": json.dumps(
                                                {
                                                    "file_path": str(target),
                                                    "old_string": "return a - b",
                                                    "new_string": "return a + b",
                                                }
                                            ),
                                        }
                                    }
                                ]
                            }
                        }
                    ]
                }
            ).encode("utf-8")

    monkeypatch.setattr("lco.coding.provider.urlopen", lambda *args, **kwargs: Response())
    provider = QwenCodeProvider(endpoint="http://ollama.test:11434", model="qwen3-coder:30b")
    result = provider.structured_edit(tmp_path, target, "return a - b", "return a + b")
    assert result.success
    assert target.read_text(encoding="utf-8") == "return a + b\n"


def test_structured_edit_fallback_rejects_outside_workspace(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("x\n", encoding="utf-8")
    provider = QwenCodeProvider(endpoint="http://ollama.test:11434", model="qwen3-coder:30b")
    result = provider.structured_edit(tmp_path, Path("..") / "outside.py", "x", "y")
    assert not result.success
    assert "target file does not exist" in result.error or "outside" in result.error


def test_natural_text_filename_does_not_include_content_clause() -> None:
    request = OpenClawCapabilityRouter._classify_impl(
        "crea un file di testo chiamato audit.txt contenente FUNZIONA"
    )
    assert request is not None
    assert request.name == "audit.txt"
    assert request.content == "FUNZIONA"


class _FakeProvider:
    def __init__(self, ready: bool, result: CodingResult) -> None:
        self.ready = ready
        self.result = result
        self.calls = 0

    def availability(self) -> dict[str, object]:
        return {"available": self.ready, "model_configured": self.ready}

    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze") -> CodingResult:
        self.calls += 1
        return self.result

    def cancel(self) -> None:
        return None


def test_auto_provider_prefers_qwen_code() -> None:
    qwen = _FakeProvider(True, CodingResult("qwen-code", "modify", True, 0, "ok", "", 1.0))
    ollama = _FakeProvider(True, CodingResult("ollama", "modify", True, 0, "fallback", "", 1.0))
    provider = AutoCodingProvider(qwen, ollama)
    result = provider.run("task", Path("."))
    assert result.provider == "qwen-code"
    assert provider.last_provider == "QWEN_CODE"
    assert qwen.calls == 1
    assert ollama.calls == 0


def test_auto_provider_falls_back_to_ollama_after_qwen_failure() -> None:
    qwen = _FakeProvider(True, CodingResult("qwen-code", "modify", False, 1, "", "error", 1.0, error="failed"))
    ollama = _FakeProvider(True, CodingResult("ollama", "modify", True, 0, "plan", "", 1.0))
    provider = AutoCodingProvider(qwen, ollama)
    result = provider.run("task", Path("."))
    assert result.provider == "ollama"
    assert provider.last_provider == "OLLAMA"
    assert qwen.calls == 1
    assert ollama.calls == 1
