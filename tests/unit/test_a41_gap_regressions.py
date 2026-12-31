from __future__ import annotations

import hashlib
import tkinter as tk
from pathlib import Path
from typing import Any, cast

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.gui.controller import GuiController
from lco.gui.mission_control import MissionControlView
from lco.gui.operational_panel import OperationalPanel
from lco.monitoring import MissionHealthEngine
from lco.runtime import ProductRunStatus
from lco.workflows import WorkflowDefinition, WorkflowEngine, WorkflowStep


def _config(tmp_path: Path) -> ApplicationConfig:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return ApplicationConfig(
        persistence_dir=tmp_path / "state",
        workspace=workspace,
        log_dir=tmp_path / "logs",
        action_roots=(workspace,),
    )


def _disable_provider_probe(monkeypatch: Any) -> None:
    def complete_without_network(_controller: GuiController) -> None:
        return

    monkeypatch.setattr(
        GuiController,
        "_refresh_providers_worker",
        complete_without_network,
    )


def _buttons(widget: tk.Misc) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for child in widget.winfo_children():
        if child.winfo_class() == "TButton":
            found[str(child.cget("text"))] = child
        found.update(_buttons(child))
    return found


def test_workflow_preview_never_exposes_silent_auto_pair(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    _disable_provider_probe(monkeypatch)
    controller = GuiController(config=_config(tmp_path))

    preview = controller.workflow_preview(
        "correggi il bug nel progetto e verifica i test"
    )

    assert (preview["provider"], preview["model"]) != ("AUTO", "AUTO")
    assert preview["provider"] == "PENDING"
    assert preview["model"] == "PENDING"
    assert preview["routing_status"] == "PENDING"
    assert "nessuna selezione implicita" in str(preview["routing_reason"])


def test_workflow_health_requires_structured_edit_and_test_handlers(
    tmp_path: Path,
) -> None:
    application = build_application(_config(tmp_path))
    assert {"structured_edit", "test"} <= set(
        application.workflow_engine.handler_names()  # type: ignore[union-attr]
    )

    healthy = MissionHealthEngine(application, tmp_path).snapshot()
    workflow_health = next(
        item for item in healthy["checks"] if item["component"] == "WORKFLOW"
    )
    assert workflow_health["status"] == "OK"
    assert {"structured_edit", "test"} <= set(workflow_health["evidence"]["handlers"])

    application.workflow_engine = WorkflowEngine(
        application.config.workspace,
        state_dir=tmp_path / "isolated-workflows",
    )
    degraded = MissionHealthEngine(application, tmp_path).snapshot()
    missing_health = next(
        item for item in degraded["checks"] if item["component"] == "WORKFLOW"
    )
    assert missing_health["status"] == "ERROR"
    assert "structured_edit" in missing_health["reason"]
    assert "test" in missing_health["reason"]


def test_controller_real_action_is_flattened_and_full_cycle_restores_hash(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    _disable_provider_probe(monkeypatch)
    controller = GuiController(config=_config(tmp_path))
    target = controller.application.config.workspace / "governed.txt"
    target.write_text("prima", encoding="utf-8")
    original_hash = hashlib.sha256(target.read_bytes()).hexdigest()

    created = controller.create_real_local_update(target, "dopo")
    plan = cast(dict[str, object], created["plan"])
    action_id = str(plan["action_id"])
    details = controller.real_action_details(action_id)

    assert details["action_id"] == action_id
    assert Path(str(details["target"])) == target
    assert len(str(details["plan_hash"])) == 64

    approved = controller.approve_real_action(
        action_id,
        user_confirmation_event="a41-explicit-test-confirmation",
        plan_hash=str(details["plan_hash"]),
    )
    assert approved["status"] == "APPROVED"
    assert controller.freeze_real_action(action_id)["status"] == "FROZEN"

    executed = controller.execute_real_action(action_id)
    assert executed["status"] == "COMPLETED"
    assert target.read_text(encoding="utf-8") == "dopo"
    assert hashlib.sha256(target.read_bytes()).hexdigest() != original_hash

    rolled_back = controller.rollback_real_action(action_id)
    assert rolled_back["status"] == "ROLLED_BACK"
    assert hashlib.sha256(target.read_bytes()).hexdigest() == original_hash

    history = controller.real_action_history()
    current = next(item for item in history if item["action_id"] == action_id)
    assert current["target"] == str(target)
    assert current["plan_hash"] == details["plan_hash"]


def test_all_work_history_aggregates_product_workflow_and_core_sources(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    _disable_provider_probe(monkeypatch)
    controller = GuiController(config=_config(tmp_path))

    controller.run("elemento core e product run")
    engine = controller.application.workflow_engine
    assert engine is not None
    engine.register(
        WorkflowDefinition(
            "a41-history",
            "A41 history",
            "workflow locale per history",
            "1.0.0",
            "developer-demo",
            steps=(WorkflowStep("done", "Completa", "noop"),),
        )
    )
    workflow = engine.run(
        "a41-history",
        {},
        provider="local-tools",
        model="deterministic",
    )
    store = controller.application.run_store
    assert store is not None
    explicit = store.create(
        "run esplicito",
        agent_id="a41-agent",
        provider="local-tools",
        model="deterministic",
    )
    store.update(explicit.run_id, status=ProductRunStatus.COMPLETED)

    history = controller.all_work_history()

    assert {"RUN", "WORKFLOW", "CORE"} <= {
        str(item["source"]) for item in history
    }
    assert any(item["id"] == workflow.run_id for item in history)
    assert any(item["id"] == explicit.run_id for item in history)
    assert all(
        {"id", "source", "status", "task", "agent", "model", "created_at"}
        <= set(item)
        for item in history
    )


def test_operational_panel_renders_nested_and_missing_values_without_raw_data() -> None:
    root = tk.Tk()
    root.withdraw()
    panel = OperationalPanel(
        root,
        "Impostazioni operative",
        lambda: {
            "status": "READY",
            "optional_value": None,
            "nested": {"secret": "hidden"},
            "items": ["one", "two"],
        },
    )
    try:
        rendered = panel.status.get()
        assert "None" not in rendered
        assert "{" not in rendered
        assert "}" not in rendered
        assert "Optional value: —" in rendered
        assert "Nested: 1 dettagli" in rendered
        assert "Items: 2 elementi" in rendered
    finally:
        panel.destroy()
        root.destroy()


def test_human_gate_refusal_never_calls_approval(
    monkeypatch: Any,
) -> None:
    calls: list[str] = []

    class Controller:
        def real_action_details(self, action_id: str) -> dict[str, object]:
            calls.append(f"details:{action_id}")
            return {
                "action_id": action_id,
                "target": "sandbox.txt",
                "plan_hash": "frozen-plan-hash",
            }

        def approve_real_action(self, *_args: object, **_kwargs: object) -> None:
            calls.append("APPROVAL_CALLED")

    class Status:
        value = ""

        def set(self, value: str) -> None:
            self.value = value

    class View:
        controller = Controller()
        status = Status()

        @staticmethod
        def _selected_action_id() -> str:
            return "action-refused"

        @staticmethod
        def _background(_name: str, _action: object) -> None:
            calls.append("BACKGROUND_CALLED")

    view = View()
    monkeypatch.setattr(
        "lco.gui.mission_control.messagebox.askyesno",
        lambda *args, **kwargs: False,
    )

    MissionControlView.approve_selected_action(cast(Any, view))

    assert calls == ["details:action-refused"]
    assert "nessuna esecuzione" in view.status.value
