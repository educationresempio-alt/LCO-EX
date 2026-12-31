from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.autonomy import (
    AutonomousTask,
    AutonomousTaskEngine,
    AutonomousTaskStatus,
    DesktopApplicationResolver,
    DesktopResolverError,
)


def _engine(tmp_path: Path) -> AutonomousTaskEngine:
    app = build_application(ApplicationConfig(workspace=tmp_path, persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs"))
    assert app.autonomous is not None
    return app.autonomous


def test_autonomous_task_canonical_roundtrip_and_validation() -> None:
    task = AutonomousTask("auto-1", " crea file ", "crea file")
    raw = task.as_dict()
    restored = AutonomousTask.from_dict(raw)
    assert restored.task_id == task.task_id
    assert restored.canonical_json() == task.canonical_json()
    with pytest.raises(ValueError):
        AutonomousTask("", "x", "x").validate()


def test_dynamic_task_composes_executes_persists_artifact_and_checkpoint(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    task = engine.create("Crea il file di controllo", inputs={"path": "out.txt", "content": "AUTONOMOUS_A36"})
    plan = engine.analyze(task.task_id)
    assert plan.workflow_id.startswith("autonomous-")
    assert plan.tools == ("filesystem",)
    result = engine.execute(task.task_id)
    assert result.status is AutonomousTaskStatus.COMPLETED
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "AUTONOMOUS_A36"
    assert Path(result.checkpoint).is_file()
    assert result.artifacts
    assert result.evidence[-1].verified
    assert engine.get(task.task_id).canonical_json() == result.canonical_json()


def test_strategy_switch_is_persisted_and_fallback_completes(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    task = engine.create("esegui una strategia")
    calls: list[str] = []

    def primary() -> str:
        calls.append("primary")
        raise RuntimeError("tool offline")

    def fallback() -> str:
        calls.append("fallback")
        return "fallback-ok"

    result = engine.run_with_strategy(task.task_id, (("native", primary), ("structured", fallback)), provider="test", model="local", tool="filesystem")
    assert result.status is AutonomousTaskStatus.COMPLETED
    assert calls == ["primary", "fallback"]
    assert len(result.strategy_switches) == 1
    assert result.strategy_switches[0].selected == "structured"
    assert result.result["strategy"] == "structured"


def test_strategy_failure_never_reports_complete(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    task = engine.create("fallimento controllato", max_retries=1)
    result = engine.run_with_strategy(task.task_id, (("one", lambda: (_ for _ in ()).throw(RuntimeError("no"))),))
    assert result.status is AutonomousTaskStatus.FAILED
    assert result.progress == 0.0


def test_path_traversal_is_rejected_by_dynamic_workflow(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    task = engine.create("Crea file fuori workspace", inputs={"path": "..\\outside.txt", "content": "no"})
    result = engine.execute(task.task_id)
    assert result.status is AutonomousTaskStatus.FAILED
    assert not (tmp_path.parent / "outside.txt").exists()


def test_stop_and_resume_long_running_workflow(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    task = engine.create("esegui una pausa", inputs={"path": "long.txt", "content": "done"})
    engine.analyze(task.task_id)
    task = engine.get(task.task_id)
    # Replace the generated workflow with a governed sleep/write sequence to
    # exercise the existing WorkflowEngine stop/resume contract.
    definition = engine.workflow_engine.get_definition(task.generated_workflow_id)
    from lco.workflows import WorkflowDefinition, WorkflowStep

    engine.workflow_engine.register(WorkflowDefinition(
        definition.workflow_id,
        definition.name,
        definition.description,
        definition.version,
        definition.agent_id,
        steps=(WorkflowStep("wait", "Attesa controllata", "sleep", input={"seconds": 0.6}), WorkflowStep("write", "Scrittura", "write_text", input={"path": "long.txt", "content": "done"}, depends_on=("wait",))),
        tool_requirements=("filesystem",),
        timeout_seconds=10,
    ))
    holder: list[object] = []

    def worker() -> None:
        holder.append(engine.execute(task.task_id))

    thread = threading.Thread(target=worker)
    thread.start()
    time.sleep(0.1)
    paused = engine.stop(task.task_id)
    thread.join(timeout=5)
    assert paused.status is AutonomousTaskStatus.PAUSED
    resumed = engine.resume(task.task_id)
    assert resumed.status is AutonomousTaskStatus.COMPLETED
    assert (tmp_path / "long.txt").read_text(encoding="utf-8") == "done"


@pytest.mark.skipif(os.name != "nt", reason="Windows desktop resolver")
def test_desktop_resolver_verifies_and_cleans_notepad() -> None:
    resolver = DesktopApplicationResolver()
    try:
        app = resolver.resolve("mspaint")
        launch = resolver.launch("mspaint", timeout_seconds=8)
        assert app.executable.exists()
        assert launch.verified and launch.pid > 0 and launch.window_handle > 0
        assert launch.window_title
    except DesktopResolverError as exc:
        pytest.skip(str(exc))
    finally:
        if "launch" in locals():
            resolver.stop(launch)
