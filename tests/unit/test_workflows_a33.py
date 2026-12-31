from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.gui.controller import GuiController
from lco.workflows import (
    ArtifactManager,
    HumanGate,
    RetryPolicy,
    StepResult,
    StepStatus,
    TaskIntakeRequest,
    UserTaskIntake,
    WorkflowDefinition,
    WorkflowEngine,
    WorkflowStatus,
    WorkflowStep,
    workflow_templates,
)


def _definition(workflow_id: str = "demo") -> WorkflowDefinition:
    return WorkflowDefinition(
        workflow_id,
        "Demo workflow",
        "workflow test",
        "1.0.0",
        "developer-demo",
        steps=(
            WorkflowStep("write", "Scrivi", "write_text", input={"path": "out.txt", "content": "ok"}),
            WorkflowStep("read", "Leggi", "read_text", depends_on=("write",), input={"path": "out.txt"}),
            WorkflowStep("report", "Report", "generate_markdown", depends_on=("read",), input={"path": "report.md", "body": "${read.text}"}),
        ),
        tool_requirements=("filesystem",),
        artifact_outputs=("txt", "md"),
    )


def test_definition_validates_dependencies_and_duplicate_ids() -> None:
    _definition().validate()
    with pytest.raises(ValueError, match="unknown dependency"):
        WorkflowDefinition("bad", "bad", "", "1", "a", steps=(WorkflowStep("x", "x", "noop", depends_on=("missing",)),)).validate()


def test_artifact_manager_hashes_and_rejects_external_paths(tmp_path: Path) -> None:
    manager = ArtifactManager(tmp_path / "artifacts")
    path = tmp_path / "artifacts" / "result.txt"
    path.write_text("hello", encoding="utf-8")
    record = manager.register(path, run_id="r1", workflow_id="w1", source_step="s1")
    assert record.hash and record.size == 5 and manager.verify(record.artifact_id)
    with pytest.raises(ValueError, match="outside"):
        manager.register(tmp_path / "outside.txt", run_id="r1", workflow_id="w1", source_step="s1")


def test_multistep_workflow_persists_outputs_and_artifacts(tmp_path: Path) -> None:
    engine = WorkflowEngine(tmp_path)
    engine.register(_definition())
    run = engine.run("demo", {})
    assert run.status is WorkflowStatus.COMPLETED
    assert [step.status for step in run.steps] == [StepStatus.COMPLETED] * 3
    assert (tmp_path / "out.txt").read_text(encoding="utf-8") == "ok"
    assert len(engine.artifacts_for(run.run_id)) == 2
    reopened = engine.get_run(run.run_id)
    assert reopened.outputs["read"]["text"] == "ok"
    assert engine.history()[0].run_id == run.run_id


def test_retry_reexecutes_failed_step(tmp_path: Path) -> None:
    engine = WorkflowEngine(tmp_path)
    attempts = {"count": 0}

    def flaky(_step: WorkflowStep, _run: object, _values: dict[str, object]) -> StepResult:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError("transient")
        return StepResult({"ok": True})

    engine.register_handler("flaky", flaky)  # type: ignore[arg-type]
    definition = WorkflowDefinition("retry", "Retry", "", "1", "a", steps=(WorkflowStep("flaky", "Flaky", "flaky", retry_policy=RetryPolicy(2)),))
    engine.register(definition)
    run = engine.run("retry", {})
    assert run.status is WorkflowStatus.COMPLETED and attempts["count"] == 2
    assert run.retry_count == 1


def test_human_gate_waits_then_approves(tmp_path: Path) -> None:
    engine = WorkflowEngine(tmp_path)
    definition = WorkflowDefinition("gate", "Gate", "", "1", "a", steps=(WorkflowStep("write", "Write", "write_text", gate=HumanGate.CONFIRM_REQUIRED, input={"path": "protected.txt", "content": "approved"}),), human_gates=(HumanGate.CONFIRM_REQUIRED,))
    engine.register(definition)
    waiting = engine.run("gate", {})
    assert waiting.status is WorkflowStatus.WAITING_USER
    assert not (tmp_path / "protected.txt").exists()
    completed = engine.resume(waiting.run_id, approval=True)
    assert completed.status is WorkflowStatus.COMPLETED
    assert (tmp_path / "protected.txt").read_text(encoding="utf-8") == "approved"


def test_stop_resume_and_blocked_path(tmp_path: Path) -> None:
    engine = WorkflowEngine(tmp_path)
    definition = WorkflowDefinition("long", "Long", "", "1", "a", steps=(WorkflowStep("wait", "Wait", "sleep", input={"seconds": 0.4}), WorkflowStep("write", "Write", "write_text", depends_on=("wait",), input={"path": "done.txt", "content": "done"})))
    engine.register(definition)
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(engine.run("long", {})), daemon=True)
    thread.start()
    time.sleep(0.05)
    run = engine.history()[0]
    engine.stop(run.run_id)
    thread.join(timeout=2)
    assert engine.get_run(run.run_id).status is WorkflowStatus.STOPPED
    resumed = engine.resume(run.run_id)
    assert resumed.status is WorkflowStatus.COMPLETED

    bad = WorkflowDefinition("bad-path", "Bad", "", "1", "a", steps=(WorkflowStep("write", "Write", "write_text", input={"path": "..\\outside.txt", "content": "bad"}),))
    engine.register(bad)
    assert engine.run("bad-path", {}).status is WorkflowStatus.FAILED


def test_intake_selects_workflow_and_templates_are_complete(tmp_path: Path) -> None:
    engine = WorkflowEngine(tmp_path)
    for definition in workflow_templates():
        engine.register(definition)
    plan = UserTaskIntake(engine).plan(TaskIntakeRequest("confronta due file CSV e salva il report"))
    assert plan.workflow_id == "compare-datasets"
    assert "filesystem" in plan.tools
    assert {item.workflow_id for item in engine.definitions()} >= {"document-data-report", "browser-readonly", "local-automation", "custom-workflow"}


def test_gui_new_work_intake_preview_and_execution(tmp_path: Path) -> None:
    controller = GuiController(
        build_application(
            ApplicationConfig(workspace=tmp_path, persistence_dir=tmp_path / "state")
        )
    )
    preview = controller.workflow_preview("confronta due dataset", workspace=tmp_path)
    assert preview["workflow_id"] == "compare-datasets"
    left, right = tmp_path / "left.txt", tmp_path / "right.txt"
    left.write_text("a", encoding="utf-8")
    right.write_text("b", encoding="utf-8")
    result = controller.start_workflow(
        "confronta due dataset",
        workspace=tmp_path,
        inputs={"left": str(left), "right": str(right), "report_path": "gui-report.json"},
    )
    assert result["status"] == "COMPLETED"
    assert (tmp_path / "gui-report.json").is_file()
