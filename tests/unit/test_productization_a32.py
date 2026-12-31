from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.agents import AgentRegistry, create_demo_agents
from lco.application.config import ApplicationConfig
from lco.application.product_config import ProductSettings
from lco.monitoring import HealthCenter, HealthLevel
from lco.providers import (
    ModelRouter,
    ProductTaskType,
    ProviderCatalog,
    ProviderDescriptor,
    ProviderKind,
    ProviderState,
    RoutingMode,
)
from lco.runtime import ProductRunStatus, RunStore, ToolGovernance


def _catalog() -> ProviderCatalog:
    return ProviderCatalog(
        (
            ProviderDescriptor(
                "ollama-lan",
                "Ollama LAN",
                ProviderKind.OLLAMA,
                "http://127.0.0.1:11434",
                "gemma3:12b",
                ("gemma3:12b", "qwen3.6:35b-a3b"),
                ("text", "structured_json"),
                True,
                ProviderState.READY,
            ),
            ProviderDescriptor(
                "qwen-code",
                "Qwen Code",
                ProviderKind.QWEN_CODE,
                "http://127.0.0.1:11434",
                "qwen3-coder:30b",
                ("qwen3-coder:30b",),
                ("coding", "tools"),
                True,
                ProviderState.READY,
                tool_support=True,
            ),
        )
    )


def test_model_router_auto_and_manual_selection() -> None:
    router = ModelRouter(_catalog())
    coding = router.route(ProductTaskType.CODING, tools=True)
    assert coding.provider_id == "qwen-code"
    assert "task_type=coding" in coding.reason
    manual = router.route(ProductTaskType.GENERAL, mode=RoutingMode.MANUAL, provider_id="ollama-lan", model="gemma3:12b")
    assert manual.provider_id == "ollama-lan"
    with pytest.raises(ValueError, match="manual routing"):
        router.route(ProductTaskType.GENERAL, mode=RoutingMode.MANUAL)


def test_model_router_rejects_unavailable_provider() -> None:
    catalog = ProviderCatalog((ProviderDescriptor("offline", "Offline", ProviderKind.OLLAMA, default_model="x", models=("x",), state=ProviderState.ERROR),))
    with pytest.raises(RuntimeError, match="no ready"):
        ModelRouter(catalog).route(ProductTaskType.GENERAL)


def test_product_settings_preserve_existing_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"ollama": {"endpoint": "http://ollama.test:11434", "model": "gemma3:12b"}, "custom": {"keep": True}}), encoding="utf-8")
    monkeypatch.setenv("LCO_CONFIG_PATH", str(config_path))
    settings = ProductSettings.from_application(ApplicationConfig(workspace=tmp_path))
    settings.to_json(config_path)
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    assert raw["custom"]["keep"] is True
    assert raw["ollama"]["model"] == "gemma3:12b"
    assert raw["productization"]["routing_mode"] == "AUTO"


def test_run_store_persists_stop_and_recovers_interrupted(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    record = store.create("demo task", agent_id="developer-demo")
    store.update(record.run_id, status=ProductRunStatus.RUNNING, process_id=999_999, phase="running")
    store.stop(record.run_id)
    assert store.get(record.run_id).status is ProductRunStatus.STOPPED
    interrupted = store.create("crashed task")
    store.update(interrupted.run_id, status=ProductRunStatus.RUNNING, process_id=999_999)
    recovered = store.recover(process_alive=lambda _pid: False)
    assert recovered and recovered[0].status is ProductRunStatus.INTERRUPTED
    assert store.summary()["latest"] is not None


def test_controlled_powershell_runs_only_allowlisted_workspace_script(tmp_path: Path) -> None:
    script = tmp_path / "safe.ps1"
    script.write_text("Write-Output 'A32_OK'\nSet-Content -LiteralPath (Join-Path $PSScriptRoot 'result.txt') -Value 'A32_OK'\n", encoding="utf-8")
    result = ToolGovernance(tmp_path).run_powershell(script)
    assert result.status == "PASS"
    assert "A32_OK" in result.stdout
    assert (tmp_path / "result.txt").read_text(encoding="utf-8") == "A32_OK\n"
    blocked = tmp_path / "blocked.ps1"
    blocked.write_text("Remove-Item *", encoding="utf-8")
    assert ToolGovernance(tmp_path).run_powershell(blocked).status == "REJECTED"


def test_demo_agents_are_discovered_with_product_metadata(tmp_path: Path) -> None:
    root = tmp_path / "agents"
    registry = AgentRegistry(root / "registry.json", (root,))
    created = create_demo_agents(root, tmp_path / "workspace", registry)
    assert {item.category for item in created} == {"developer", "automation"}
    discovered = {item.agent_id: item for item in registry.discover()}
    assert discovered["developer-demo"].preferred_model == "qwen3-coder:30b"
    assert "browser_cdp" in discovered["general-automation-demo"].capabilities


def test_health_center_reports_workspace_and_provider_state(tmp_path: Path) -> None:
    settings = ProductSettings("http://127.0.0.1:1", "gemma3:12b", "qwen3.6:35b-a3b", workspace=tmp_path)
    checks = HealthCenter(settings, _catalog()).check(browser_available=False)
    assert any(item.component == "workspace" and item.level is HealthLevel.OK for item in checks)
    assert any(item.component == "browser-cdp" and item.level is HealthLevel.WARNING for item in checks)
