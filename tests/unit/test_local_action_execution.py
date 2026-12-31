from __future__ import annotations

import json
from pathlib import Path
import tkinter as tk

import pytest

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.application.local_actions import (
    ActionIntent,
    IntentClass,
    KnownFolderResolver,
    LocalActionError,
    LocalFilesystemExecutor,
    LocalFilesystemPolicy,
    RequestedAction,
    action_audit,
    action_metadata,
    classify_intent,
)
from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest
from lco.gui.controller import GuiController
from lco.gui.new_work_view import NewWorkView, action_plan_text
from lco.gui.view_models import WorkMode, WorkPlan
from lco.orchestrator.outcome_pipeline import OutcomePipeline


REQUEST = "creami una cartella su desktop che si chima bobbolo"
LOCAL_MODE_REQUEST = "creami una cartella sul desktop che si chiama il mio principe"


def policy(tmp_path: Path, desktop: Path | None = None) -> LocalFilesystemPolicy:
    desktop = desktop or tmp_path / "Desktop"
    desktop.mkdir(exist_ok=True)
    resolver = KnownFolderResolver(
        environment={"LCO_DESKTOP_PATH": str(desktop)}, home=tmp_path
    )
    return LocalFilesystemPolicy(tmp_path, resolver=resolver)


def test_create_directory_request_is_a_write_action() -> None:
    intent = classify_intent(REQUEST)
    assert intent.intent_class is IntentClass.WRITE_ACTION
    assert intent.requested_action is RequestedAction.CREATE_DIRECTORY
    assert intent.location == "desktop"
    assert intent.name == "bobbolo"


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("crea sul desktop la cartella LCO_Verifica_Bravo", "LCO_Verifica_Bravo"),
        ("puoi creare una cartella sul desktop con il nome LCO_Verifica_Charlie", "LCO_Verifica_Charlie"),
        ("sul desktop crea una directory denominata LCO_Verifica_Delta", "LCO_Verifica_Delta"),
        ("voglio una nuova cartella sul desktop chiamata LCO_Verifica_Echo", "LCO_Verifica_Echo"),
        ("crea una directory sul desktop denominata LCO_Verifica_Foxtrot", "LCO_Verifica_Foxtrot"),
        ("prepara sul desktop una cartella che si chiama LCO_Verifica_Golf", "LCO_Verifica_Golf"),
    ],
)
def test_directory_name_is_extracted_from_gui_acceptance_phrasings(
    phrase: str, expected: str
) -> None:
    intent = classify_intent(phrase)
    assert intent.intent_class is IntentClass.WRITE_ACTION
    assert intent.requested_action is RequestedAction.CREATE_DIRECTORY
    assert intent.location == "desktop"
    assert intent.name == expected


def test_echo_is_not_a_final_executor_for_write_action(tmp_path: Path) -> None:
    app = build_application(ApplicationConfig(persistence_dir=tmp_path / "state", workspace=tmp_path))
    request = TaskRequest(task_id="echo-write", title=REQUEST, metadata={"handler": "echo", "intent_class": "WRITE_ACTION"})
    session = app.engine.create_task(request)
    result = app.engine.start_task(session.session_id)
    outcome = app.persistence.load(f"outcome-{session.session_id}")
    assert result.status is TaskResultStatus.UNAVAILABLE
    assert outcome["status"] == "NO_EXECUTOR_AVAILABLE"
    assert outcome["attempts"] == 0


@pytest.mark.parametrize("handler", ["", "echo", "none", "null", "simulation"])
def test_global_executor_guard_rejects_non_operational_write_handlers(tmp_path: Path, handler: str) -> None:
    app = build_application(ApplicationConfig(persistence_dir=tmp_path / "state", workspace=tmp_path))
    request = TaskRequest(
        task_id=f"guard-{handler or 'empty'}",
        title=REQUEST,
        metadata={"handler": handler, "intent_class": "WRITE_ACTION"},
    )
    session = app.engine.create_task(request)
    result = app.engine.start_task(session.session_id)
    outcome = app.persistence.load(f"outcome-{session.session_id}")
    assert result.status is TaskResultStatus.UNAVAILABLE
    assert result.output["attempts"] == 0
    assert result.output["verification"]["success"] is False
    assert outcome["status"] == "NO_EXECUTOR_AVAILABLE"


def test_zero_attempt_operational_result_cannot_complete() -> None:
    result = TaskResult(task_id="zero", status=TaskResultStatus.COMPLETED, output={"intent_class": "WRITE_ACTION", "attempts": 0, "verification": {}})
    outcome = OutcomePipeline().process(result, {"intent_class": "WRITE_ACTION"})
    assert outcome.status.value == "NO_EXECUTOR_AVAILABLE"


def test_empty_verification_cannot_complete_operational_result() -> None:
    result = TaskResult(task_id="empty", status=TaskResultStatus.COMPLETED, output={"intent_class": "WRITE_ACTION", "attempts": 1, "verification": {}})
    outcome = OutcomePipeline().process(result, {"intent_class": "WRITE_ACTION"})
    assert outcome.status.value == "VERIFICATION_FAILED"


def test_directory_creation_fixture_is_real_and_verified(tmp_path: Path) -> None:
    result = LocalFilesystemExecutor(policy(tmp_path)).execute(
        TaskRequest(task_id="create", title=REQUEST, metadata=action_metadata(REQUEST))
    )
    output = result.output
    assert result.status is TaskResultStatus.COMPLETED
    assert Path(str(output["resolved_path"])).is_dir()
    assert output["attempts"] == 1
    assert output["effect_applied"] is True
    assert output["verification"]["performed"] is True
    assert output["verification"]["success"] is True


def test_existing_directory_is_idempotently_verified(tmp_path: Path) -> None:
    executor = LocalFilesystemExecutor(policy(tmp_path))
    request = TaskRequest(task_id="exists", title=REQUEST, metadata=action_metadata(REQUEST))
    executor.execute(request)
    result = executor.execute(request)
    assert result.status is TaskResultStatus.COMPLETED
    assert result.output["action_state"] == "ALREADY_EXISTS"
    assert result.output["effect_applied"] is False
    assert result.verification["success"] is True


@pytest.mark.parametrize("name", ["..", "bad/name", "bad?name", "trailing."])
def test_invalid_directory_names_are_blocked(tmp_path: Path, name: str) -> None:
    intent = ActionIntent(IntentClass.WRITE_ACTION, RequestedAction.CREATE_DIRECTORY, "desktop", name)
    request = TaskRequest(task_id="invalid", title="create", metadata={"action_intent": intent.as_dict()})
    result = LocalFilesystemExecutor(policy(tmp_path)).execute(request)
    assert result.status is TaskResultStatus.UNAVAILABLE
    assert result.output["policy_decision"] == "BLOCKED_POLICY"


def test_outside_allowlist_and_traversal_are_rejected(tmp_path: Path) -> None:
    guard = policy(tmp_path)
    with pytest.raises(LocalActionError):
        guard.authorize(Path("C:/Windows/forbidden"))
    with pytest.raises(LocalActionError):
        guard.authorize(tmp_path / "Desktop" / ".." / "outside")


def test_permission_error_is_reported_as_execution_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    executor = LocalFilesystemExecutor(policy(tmp_path))
    monkeypatch.setattr(Path, "mkdir", lambda *args, **kwargs: (_ for _ in ()).throw(PermissionError("denied")))
    result = executor.execute(TaskRequest(task_id="denied", title=REQUEST, metadata=action_metadata(REQUEST)))
    assert result.status is TaskResultStatus.FAILED
    assert "EXECUTION_FAILED" in result.errors
    assert result.output["attempts"] == 1


def test_desktop_resolver_supports_local_and_onedrive_candidates(tmp_path: Path) -> None:
    local = tmp_path / "Desktop"
    local.mkdir()
    local_resolver = KnownFolderResolver(environment={"LCO_DESKTOP_PATH": str(local)}, home=tmp_path)
    assert local_resolver.resolve("desktop") == local.resolve()
    onedrive = tmp_path / "OneDrive"
    (onedrive / "Desktop").mkdir(parents=True)
    cloud_resolver = KnownFolderResolver(environment={"OneDrive": str(onedrive)}, home=tmp_path, known_folder=lambda _: None)
    assert cloud_resolver.resolve("desktop") == (onedrive / "Desktop").resolve()


def test_controller_routes_write_to_filesystem_persists_audit_and_history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    controller = GuiController(config=ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path))
    payload = controller.run(REQUEST, "echo", task_id="controller-write")
    assert payload["result"]["status"] == "COMPLETED"
    assert payload["outcome"]["status"] == "COMPLETED"
    assert payload["audit"]["executor_selected"] == "local_filesystem"
    assert payload["audit"]["verification_result"]["success"] is True
    history = controller.sessions()
    assert history[0].executor == "local_filesystem"
    assert history[0].verification == "verificata"


def test_unannotated_entry_point_is_governed_by_core_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    app = build_application(ApplicationConfig(persistence_dir=tmp_path / "state", workspace=tmp_path))
    session = app.engine.create_task(TaskRequest(task_id="unannotated", title=REQUEST, metadata={"handler": "echo"}))
    result = app.engine.start_task(session.session_id)
    assert result.status is TaskResultStatus.COMPLETED
    assert result.output["executor"] == "local_filesystem"
    assert result.output["attempts"] == 1
    assert result.verification["success"] is True


def test_combined_mode_keeps_write_action_local_and_governed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    controller = GuiController(config=ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path))
    payload = controller.run(LOCAL_MODE_REQUEST, mode=WorkMode.ORCHESTRATED.value)
    assert payload["result"]["status"] == "COMPLETED"
    assert payload["result"]["output"]["executor"] == "local_filesystem"
    assert payload["audit"]["execution_mode"] == WorkMode.ORCHESTRATED.value
    assert payload["audit"]["cloud_used"] is False


def test_resume_preserves_governed_local_action_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    controller = GuiController(config=ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path))
    first = controller.run(LOCAL_MODE_REQUEST, task_id="resume-local", mode=WorkMode.LOCAL_ONLY.value)
    repeated = controller.application.engine.resume_task(first["session_id"])
    assert repeated.status is TaskResultStatus.COMPLETED
    assert repeated.output["executor"] == "local_filesystem"
    assert repeated.output["action_state"] == "ALREADY_EXISTS"
    assert repeated.verification["success"] is True


def test_action_audit_has_required_fields() -> None:
    result = TaskResult(task_id="audit", status=TaskResultStatus.COMPLETED, output={"attempts": 1, "executor": "local_filesystem", "verification": {"performed": True, "success": True, "method": "pathlib"}})
    audit = action_audit(result, {"intent_class": "WRITE_ACTION", "handler": "local_filesystem"})
    assert {"intent_class", "requested_action", "executor_selected", "provider_selected", "attempt_id", "attempt_count", "resolved_target", "policy_decision", "execution_started_at", "execution_finished_at", "verification_method", "verification_result", "final_status"} <= set(audit)


def test_cli_write_action_uses_real_executor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from lco.application.cli import main

    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    config = tmp_path / "config.json"
    ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path).to_json(config)
    assert main(["--config", str(config), "run", "--title", REQUEST, "--handler", "echo", "--task-id", "cli-write"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["output"]["executor"] == "local_filesystem"
    assert payload["verification"]["success"] is True


def test_gui_result_describes_real_directory_effect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    root = tk.Tk()
    root.withdraw()
    try:
        controller = GuiController(config=ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path))
        view = NewWorkView(root, controller)
        view.objective.set(REQUEST)
        view._run()
        text = view.result.get("1.0", "end")
        assert "Operazione completata" in text
        assert "è stata creata correttamente" in text
        assert "Verifica completata con successo" in text
        assert "percorso echo" not in text
        assert "{\"" not in text
    finally:
        root.destroy()


def test_local_mode_plan_and_run_use_governed_action_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setenv("LCO_DESKTOP_PATH", str(desktop))
    plan = WorkPlan(LOCAL_MODE_REQUEST, WorkMode.LOCAL_ONLY, "prepara", "", "")
    plan_text = action_plan_text(LOCAL_MODE_REQUEST, plan)
    assert "Azione: creare una cartella" in plan_text
    assert "Posizione: Desktop" in plan_text
    assert "Cloud: non utilizzato" in plan_text
    controller = GuiController(config=ApplicationConfig(persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs", workspace=tmp_path))
    payload = controller.run(LOCAL_MODE_REQUEST, mode=WorkMode.LOCAL_ONLY.value)
    result = payload["result"]
    audit = payload["audit"]
    assert result["status"] == "COMPLETED"
    assert result["output"]["executor"] == "local_filesystem"
    assert result["output"]["attempts"] == 1
    assert result["verification"]["success"] is True
    assert audit["execution_mode"] == "local_only"
    assert audit["cloud_used"] is False
    assert (desktop / "il mio principe").is_dir()
