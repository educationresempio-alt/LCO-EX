import json
from pathlib import Path

from lco.runtime import LcoRuntime, Problem, ProjectSnapshot, RuntimeConfig
from lco.application.cli import main


def snapshot():
    return ProjectSnapshot("s1", "0.1.0a7", "master", "PASS", "CLEAN")


def problem(pid="p1", status="READY", deps=()):
    return Problem(pid, "problem", 80, 70, 60, 20, deps, probability=90, status=status)


def test_runtime_evaluates_and_persists(tmp_path: Path):
    runtime = LcoRuntime(RuntimeConfig(tmp_path, 2))
    payload = runtime.evaluate([problem()], snapshot())
    assert payload["decision"]["problem_id"] == "p1"
    assert (tmp_path / "runtime_checkpoint.json").exists()
    assert runtime.status()["project"]["version"] == "0.1.0a7"


def test_runtime_rejects_dependency_cycle(tmp_path: Path):
    runtime = LcoRuntime(RuntimeConfig(tmp_path))
    try:
        runtime.evaluate([problem("a", deps=("b",)), problem("b", deps=("a",))], snapshot())
    except ValueError as exc:
        assert "cycle" in str(exc)
    else:
        raise AssertionError("cycle must be rejected")


def test_runtime_budget_is_bounded(tmp_path: Path):
    runtime = LcoRuntime(RuntimeConfig(tmp_path, 1))
    runtime.evaluate([problem()], snapshot())
    try:
        runtime.evaluate([problem()], snapshot())
    except RuntimeError as exc:
        assert "budget" in str(exc)
    else:
        raise AssertionError("budget must stop additional cycles")


def test_runtime_cli_is_stable(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["runtime", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "EMPTY"
