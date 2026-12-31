from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from lco.agents import create_demo_agents, ensure_research_agents
from lco.agents.registry import AgentRegistry
from lco.application.config import ApplicationConfig
from lco.monitoring import LightweightSystemMonitor


EXPECTED_MANAGED_AGENTS = {
    "developer-demo",
    "general-automation-demo",
    "job-search-agent",
    "used-market-agent",
    "price-comparison-agent",
    "stock-research-agent",
    "multi-source-agent",
}


def _config(tmp_path: Path) -> ApplicationConfig:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return ApplicationConfig(
        persistence_dir=tmp_path / "state",
        workspace=workspace,
        log_dir=tmp_path / "logs",
        action_roots=(workspace,),
    )


def test_demo_and_research_agents_have_real_runtime_tests_and_benchmark(
    tmp_path: Path,
) -> None:
    config = _config(tmp_path)
    registry = AgentRegistry(
        config.persistence_dir / "agents" / "registry.json",
        (config.persistence_dir / "agents", config.workspace / "agents"),
    )
    demos = create_demo_agents(
        config.persistence_dir / "agents" / "demos",
        config.workspace / "agents" / "demo-workspaces",
        registry,
    )
    research = ensure_research_agents(
        config.persistence_dir / "agents" / "catalog",
        config.workspace / "agents" / "catalog-workspaces",
        registry,
    )
    generated = (*demos, *research)
    assert {record.agent_id for record in generated} == EXPECTED_MANAGED_AGENTS

    for record in generated:
        manifest = Path(record.manifest_path)
        runtime = manifest.parent / "runtime.py"
        tests = tuple((manifest.parent / "tests").glob("test_*.py"))
        assert manifest.is_file()
        assert runtime.is_file()
        assert tests
        assert "def execute(" in runtime.read_text(encoding="utf-8")
        assert all("def test_" in path.read_text(encoding="utf-8") for path in tests)

        benchmark_workspace = (
            config.workspace / ".benchmarks" / record.agent_id
        ).resolve()
        benchmark = subprocess.run(
            [
                sys.executable,
                str(runtime),
                "--task",
                "genera un artifact di benchmark locale",
                "--workspace",
                str(benchmark_workspace),
            ],
            cwd=manifest.parent,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        payload = json.loads(benchmark.stdout.strip())
        artifact = Path(str(payload["artifact"])).resolve()
        artifact.relative_to(benchmark_workspace)
        assert benchmark.returncode == 0
        assert payload["status"] == "COMPLETED"
        assert payload["external_writes"] == 0
        assert payload["surf_writes"] == 0
        assert artifact.is_file()


def test_runtime_config_uses_external_data_tree_and_explicit_json_wins(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    install_root = tmp_path / "Alpha"
    data_root = tmp_path / "Data"
    monkeypatch.setenv("LCO_INSTALL_ROOT", str(install_root))
    monkeypatch.setenv("LCO_DATA_DIR", str(data_root))
    monkeypatch.delenv("LCO_APP_CONFIG_PATH", raising=False)
    monkeypatch.delenv("LCO_WORKSPACE", raising=False)

    runtime = ApplicationConfig.runtime()

    assert runtime.persistence_dir == (data_root / "state").resolve()
    assert runtime.workspace == (data_root / "workspace").resolve()
    assert runtime.log_dir == (data_root / "logs").resolve()
    assert runtime.action_roots == (runtime.workspace,)
    assert install_root not in runtime.persistence_dir.parents

    override = ApplicationConfig(
        persistence_dir=tmp_path / "custom-state",
        workspace=tmp_path / "custom-workspace",
        log_dir=tmp_path / "custom-logs",
        action_roots=(tmp_path / "custom-workspace",),
    )
    override_path = tmp_path / "explicit-config.json"
    override.to_json(override_path)
    monkeypatch.setenv("LCO_APP_CONFIG_PATH", str(override_path))

    explicit = ApplicationConfig.runtime()

    assert explicit == override


def test_system_monitor_does_not_count_unrelated_python_as_lco(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    rows = [
        {
            "ProcessId": 101,
            "Name": "python.exe",
            "CommandLine": r"C:\Python\python.exe C:\tools\worker.py",
        },
        {
            "ProcessId": 102,
            "Name": "pythonw.exe",
            "CommandLine": r"C:\Python\pythonw.exe -m lco.gui",
        },
        {"ProcessId": 103, "Name": "python.exe", "CommandLine": None},
        {"ProcessId": 104, "Name": "codex.exe", "CommandLine": "codex exec"},
        {"ProcessId": 105, "Name": "qwen.exe", "CommandLine": "qwen"},
        {"ProcessId": 106, "Name": "ollama.exe", "CommandLine": "ollama serve"},
        {"ProcessId": 107, "Name": "chrome.exe", "CommandLine": "chrome"},
    ]

    def fake_which(executable: str) -> str | None:
        return "powershell.exe" if executable in {"pwsh", "powershell"} else None

    def fake_run(command: list[str], **_kwargs: object) -> SimpleNamespace:
        joined = " ".join(command)
        stdout = "0" if "Win32_VideoController" in joined else json.dumps(rows)
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr("lco.monitoring.system_control.shutil.which", fake_which)
    monkeypatch.setattr("lco.monitoring.system_control.subprocess.run", fake_run)
    monitor = LightweightSystemMonitor(tmp_path)

    def unavailable():
        raise OSError("test fallback without native counters")
    monkeypatch.setattr(monitor._meter, "sample", unavailable)
    sample = monitor.sample()

    assert sample.process_count == len(rows)
    assert sample.relevant_processes == {
        "lco": 1,
        "codex": 1,
        "qwen": 1,
        "ollama": 1,
        "browser": 1,
    }


def test_alpha_installer_installs_wheel_without_copying_source_into_site_packages() -> None:
    repository = Path(__file__).resolve().parents[2]
    script = (repository / "scripts" / "install-alpha.ps1").read_text(
        encoding="utf-8"
    )
    normalized = " ".join(script.casefold().split())
    copy_lines = [
        line.casefold().strip()
        for line in script.splitlines()
        if line.casefold().lstrip().startswith("copy-item")
    ]

    assert "pip install --upgrade --force-reinstall $wheel" in normalized
    assert copy_lines
    assert all("site-packages" not in line for line in copy_lines)
    assert all("'src'" not in line and '"src"' not in line for line in copy_lines)
    assert not any("lco\\src" in line or "src\\lco" in line for line in copy_lines)
    assert "join-path $root 'launch_lco.pyw'" in normalized
    assert "join-path $root 'assets\\lco.ico'" in normalized
    assert "remove-item" not in normalized or "site-packages" not in normalized


def test_generated_runtime_cli_is_real_and_confined(
    tmp_path: Path,
) -> None:
    registry = AgentRegistry(tmp_path / "registry.json", (tmp_path / "agents",))
    records = create_demo_agents(
        tmp_path / "agents",
        tmp_path / "workspace",
        registry,
    )
    for record in records:
        runtime = Path(record.manifest_path).parent / "runtime.py"
        run_workspace = tmp_path / "runs" / record.agent_id
        completed = subprocess.run(
            [
                sys.executable,
                str(runtime),
                "--task",
                "genera evidenza locale",
                "--workspace",
                str(run_workspace),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        payload = json.loads(completed.stdout.strip())
        artifact = Path(str(payload["artifact"])).resolve()
        artifact.relative_to(run_workspace.resolve())
        assert completed.returncode == 0
        assert payload["status"] == "COMPLETED"
        assert payload["external_writes"] == 0
        assert payload["surf_writes"] == 0
        assert artifact.is_file()
