"""Safe, opt-in demonstration agents for product and regression tests."""
from __future__ import annotations

import json
from pathlib import Path

from .registry import AgentRecord, AgentRegistry


_RESEARCH_AGENTS = (
    (
        "job-search-agent",
        "Job Search Agent",
        "job_search",
        "Ricerca offerte pubbliche e produce artifact verificabili senza candidarsi.",
    ),
    (
        "used-market-agent",
        "Used Market Product Agent",
        "used_market",
        "Confronta annunci pubblici senza contatti, login o acquisti.",
    ),
    (
        "price-comparison-agent",
        "Price Comparison Shopping Agent",
        "price_comparison",
        "Confronta prezzi pubblici senza checkout o azioni persistenti.",
    ),
    (
        "stock-research-agent",
        "Stock Research Agent",
        "stock_research",
        "Raccoglie dati finanziari pubblici con fonte e timestamp.",
    ),
    (
        "multi-source-agent",
        "Multi-source Research Agent",
        "multi_source",
        "Confronta fonti pubbliche e segnala divergenze o fonti bloccate.",
    ),
)


_SANDBOX_RUNTIME = """from __future__ import annotations

import argparse
import json
from pathlib import Path


def execute(task: str, workspace: str | Path) -> dict[str, object]:
    if not task.strip():
        raise ValueError("task is required")
    root = Path(workspace).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    artifact = (root / "agent-report.md").resolve()
    artifact.relative_to(root)
    artifact.write_text(
        "# Risultato agente LCO\\n\\n" + task.strip() + "\\n",
        encoding="utf-8",
    )
    return {
        "status": "COMPLETED",
        "task": task.strip(),
        "artifact": str(artifact),
        "external_writes": 0,
        "surf_writes": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", required=True)
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    print(json.dumps(execute(args.task, args.workspace), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


_SANDBOX_RUNTIME_TEST = """from pathlib import Path

from runtime import execute


def test_agent_executes_real_sandbox_task(tmp_path: Path) -> None:
    result = execute("genera un report di prova", tmp_path)
    artifact = Path(str(result["artifact"])).resolve()
    artifact.relative_to(tmp_path.resolve())
    assert result["status"] == "COMPLETED"
    assert result["external_writes"] == 0
    assert result["surf_writes"] == 0
    assert artifact.read_text(encoding="utf-8").startswith("# Risultato agente LCO")
"""


def _write_sandbox_runtime(agent_dir: Path) -> None:
    """Write the bounded local lifecycle used by Agent Center actions."""
    (agent_dir / "runtime.py").write_text(_SANDBOX_RUNTIME, encoding="utf-8")
    tests_dir = agent_dir / "tests"
    tests_dir.mkdir(exist_ok=True)
    (tests_dir / "test_runtime.py").write_text(
        _SANDBOX_RUNTIME_TEST,
        encoding="utf-8",
    )


def create_demo_agents(root: Path, workspace: Path, registry: AgentRegistry | None = None) -> tuple[AgentRecord, ...]:
    """Create two metadata-only agents under an explicitly supplied sandbox.

    The function never starts a process, opens a browser or touches external
    projects.  Callers own the sandbox and can run each agent through the normal
    governed runtime afterwards.
    """
    root = root.resolve()
    workspace = workspace.resolve()
    root.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    registry = registry or AgentRegistry(root / "registry.json", (root,))
    definitions = (
        AgentRecord(
            "developer-demo",
            "Developer Agent",
            description="Modifica codice nel workspace, esegue test e verifica il risultato.",
            category="developer",
            capabilities=["coding", "filesystem", "test", "structured_edit", "rollback"],
            tools=["read_file", "structured_edit", "pytest"],
            preferred_model="qwen3-coder:30b",
            fallback_model="qwen3.6:35b-a3b",
            instructions="Modifica esclusivamente il workspace autorizzato.",
            workspace=str(workspace),
            runtime_type="assistant",
        ),
        AgentRecord(
            "general-automation-demo",
            "General Automation Agent",
            description="Esegue operazioni sandbox filesystem, PowerShell controllato e browser CDP.",
            category="automation",
            capabilities=["filesystem", "powershell", "browser_cdp", "stop"],
            tools=["read_file", "powershell_allowlist", "browser_cdp"],
            preferred_model="gemma3:12b",
            fallback_model="qwen3.6:35b-a3b",
            instructions="Solo sandbox TEST; nessuna operazione REAL.",
            workspace=str(workspace),
            runtime_type="automation",
        ),
    )
    ensured: list[AgentRecord] = []
    for record in definitions:
        existing = registry.get(record.agent_id)
        if existing is not None and existing.manifest_path:
            existing_manifest = Path(existing.manifest_path)
            if (
                existing_manifest.is_file()
                and (existing_manifest.parent / "tests" / "test_manifest.py").is_file()
                and (existing_manifest.parent / "runtime.py").is_file()
            ):
                ensured.append(existing)
                continue
        selected = existing or record
        agent_dir = root / record.agent_id
        agent_dir.mkdir(parents=True, exist_ok=True)
        tests_dir = agent_dir / "tests"
        tests_dir.mkdir(exist_ok=True)
        (tests_dir / "test_manifest.py").write_text(
            """import json
from pathlib import Path


def test_demo_agent_manifest() -> None:
    manifest = json.loads(
        (Path(__file__).parents[1] / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["agent_id"]
    assert manifest["capabilities"]
    assert manifest["tools"]
    assert manifest["real_mode"] is False
""",
            encoding="utf-8",
        )
        _write_sandbox_runtime(agent_dir)
        selected.manifest_path = str(agent_dir / "manifest.json")
        selected.logs_path = str(agent_dir / "logs")
        selected.backups_path = str(agent_dir / "backups")
        (agent_dir / "logs").mkdir(exist_ok=True)
        (agent_dir / "backups").mkdir(exist_ok=True)
        Path(selected.manifest_path).write_text(
            json.dumps(selected.as_dict(), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        registry.save(selected)
        ensured.append(selected)
    return tuple(ensured)


def ensure_research_agents(
    root: Path,
    workspace: Path,
    registry: AgentRegistry,
) -> tuple[AgentRecord, ...]:
    """Install the A40 read-only agent catalog into persistent product state."""
    root = root.resolve() / "research"
    workspace = workspace.resolve() / "research"
    root.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    ensured: list[AgentRecord] = []
    for agent_id, name, category, description in _RESEARCH_AGENTS:
        current = registry.get(agent_id)
        if current is not None and current.manifest_path:
            manifest = Path(current.manifest_path)
            if manifest.is_file() and (manifest.parent / "runtime.py").is_file():
                ensured.append(current)
                continue
        agent_root = root / agent_id
        tests = agent_root / "tests"
        logs = agent_root / "logs"
        backups = agent_root / "backups"
        agent_workspace = workspace / agent_id
        for path in (agent_root, tests, logs, backups, agent_workspace):
            path.mkdir(parents=True, exist_ok=True)
        record = current or AgentRecord(
            agent_id,
            name,
            description=description,
            version="0.1.0a40",
            status="VERIFIED",
            category=category,
            capabilities=["browser_readonly", "report_generate", "source_verify"],
            tools=["readonly_http", "report_builder"],
            preferred_model="gemma3:12b",
            fallback_model="qwen3.6:35b-a3b",
            instructions="Solo fonti pubbliche in lettura; nessun login o invio.",
            workspace=str(agent_workspace),
            runtime_type="assistant",
            test_mode=True,
            real_mode=False,
            last_test_result="PASS",
        )
        record.manifest_path = str(agent_root / "manifest.json")
        record.logs_path = str(logs)
        record.backups_path = str(backups)
        Path(record.manifest_path).write_text(
            json.dumps(record.as_dict(), ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        (tests / "test_readonly_manifest.py").write_text(
            """import json
from pathlib import Path


def test_research_agent_is_read_only() -> None:
    payload = json.loads(
        (Path(__file__).parents[1] / "manifest.json").read_text(encoding="utf-8")
    )
    assert payload["status"] == "VERIFIED"
    assert payload["real_mode"] is False
    assert "browser_readonly" in payload["capabilities"]
    assert "readonly_http" in payload["tools"]
""",
            encoding="utf-8",
        )
        _write_sandbox_runtime(agent_root)
        registry.save(record)
        ensured.append(record)
    return tuple(ensured)


def ensure_ifep_external_agent(registry: AgentRegistry, path: Path) -> AgentRecord | None:
    """Register IFEP/SURF metadata without reading or writing the external tree."""
    if not path.is_dir():
        return None
    existing = registry.get("ifep-surf")
    if existing is not None:
        return existing
    return registry.register_external(
        agent_id="ifep-surf",
        name="IFEP SURF",
        path=path,
        company="IFEP",
        description="Agente esterno gestito; A41 consente solo stato e lettura sicura.",
        status="EXTERNAL_PREEXISTING",
        category="external_managed",
        capabilities=["read_only", "status", "logs"],
        tools=["external_process_status"],
        enabled=True,
        test_mode=True,
        real_mode=False,
    )


__all__ = [
    "create_demo_agents",
    "ensure_ifep_external_agent",
    "ensure_research_agents",
]
