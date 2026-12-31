import json
from pathlib import Path

from lco.application.cli import main


def test_memory_closure_commands_return_stable_json(capsys) -> None:
    commands = ("baseline-check", "contracts", "chapter-summary", "transition-contract", "closure-report")
    for command in commands:
        assert main(["memory", command]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert isinstance(payload, dict)


def test_memory_baseline_check_reports_readiness(capsys) -> None:
    assert main(["memory", "baseline-check"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["valid"] is True
    assert payload["readiness_score"] == 100.0


def test_memory_closure_documentation_is_complete() -> None:
    root = Path(__file__).parents[2]
    required = (
        "README.md", "ARCHITECTURE.md", "DEVELOPMENT.md", "SECURITY.md",
        "CHANGELOG.md", "CODEX_CONTEXT.md",
        "docs/architecture/memory-engine-overview.md",
        "docs/architecture/memory-contract-registry.md",
        "docs/architecture/learning-transition-contract.md",
        "docs/releases/memory-baseline-manifest.md",
        "docs/releases/chapter-9-closure-report.md",
        "docs/operations/memory-engine-handoff.md",
    )
    assert all((root / item).is_file() for item in required)
