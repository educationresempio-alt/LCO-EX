from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from typing import Any, cast

from lco.application.config import ApplicationConfig
from lco.gui.controller import GuiController
from lco.gui.mission_control import MissionControlView
from lco.monitoring import (
    FullDiagnosticService,
    LightweightSystemMonitor,
    ObservabilityLogStore,
    SystemMetricSnapshot,
)


def _config(tmp_path: Path) -> ApplicationConfig:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    return ApplicationConfig(
        persistence_dir=tmp_path / "state",
        workspace=workspace,
        log_dir=tmp_path / "logs",
        action_roots=(workspace,),
    )


def test_system_monitor_collects_real_bounded_metrics(tmp_path: Path) -> None:
    log = tmp_path / "lco.log"
    log.write_text("event\n", encoding="utf-8")
    monitor = LightweightSystemMonitor(tmp_path, log_paths=(log,))

    first = monitor.sample(queue_depth=2, active_runs=1, retry_count=3)
    second = monitor.sample(queue_depth=0)

    assert first.logical_cpus >= 1
    assert first.disk_total_bytes > 0
    assert first.disk_free_bytes > 0
    assert first.log_bytes == log.stat().st_size
    assert first.queue_depth == 2
    assert first.active_runs == 1
    assert first.retry_count == 3
    assert second.process_count >= 0
    assert set(second.relevant_processes) == {
        "lco",
        "codex",
        "qwen",
        "ollama",
        "browser",
    }


def test_observability_logs_separate_user_technical_and_audit(tmp_path: Path) -> None:
    store = ObservabilityLogStore(tmp_path / "logs")
    store.write(
        "user",
        "Traceback (most recent call last): problema leggibile",
    )
    store.write("tech", "provider error", api_key="secret-value")
    store.write("audit", "azione controllata", surf_writes=0)

    user = store.tail("user")
    technical = json.loads(store.tail("tech")[0])
    audit = json.loads(store.tail("audit")[0])

    assert "Traceback" not in user[0]
    assert "Errore interno registrato" in user[0]
    assert technical["details"]["api_key"] == "[REDACTED]"
    assert audit["details"]["surf_writes"] == 0


def test_full_diagnostic_persists_machine_and_human_evidence(tmp_path: Path) -> None:
    metric = SystemMetricSnapshot(
        "2026-08-22T00:00:00+00:00",
        12.5,
        8,
        10,
        20,
        30,
        40,
        2,
        {"lco": 1},
    )
    service = FullDiagnosticService(
        tmp_path / "diagnostics",
        health=lambda: {"status": "OK", "checks": []},
        metrics=lambda: metric,
        context=lambda: {"token": "must-not-leak", "version": "test"},
    )

    result = service.run()
    payload = json.loads(Path(result["json"]).read_text(encoding="utf-8"))

    assert result["status"] == "PASS"
    assert Path(result["markdown"]).is_file()
    assert payload["context"]["token"] == "[REDACTED]"
    assert payload["remote_access_guard"] == {
        "status": "PASS",
        "mode": "READ_ONLY",
        "network_changes": 0,
    }
    assert payload["surf_writes"] == 0


def test_controller_composes_factory_and_creates_verified_agent(tmp_path: Path) -> None:
    controller = GuiController(config=_config(tmp_path))

    created = controller.create_agent_from_chat(
        "Analizza file CSV locali e genera un report verificato",
        name="A41 Sandbox Agent",
        target_domain="office",
    )
    snapshot = controller.mission_control_snapshot()

    assert created["status"] == "VERIFIED"
    assert created["test"]["exit_code"] == 0
    assert created["scorecard"]["promotion_ready"] is True
    assert created["surf_writes"] == 0
    assert any(
        item["agent_id"] == "a41-sandbox-agent"
        for item in snapshot["agents"]["agents"]
    )
    assert snapshot["security"]["surf_writes"] == 0
    assert snapshot["security"]["remote_access_guard"] == "READ_ONLY"
    assert snapshot["agents"]["count"] >= 4


def test_mission_control_exposes_all_real_product_centers() -> None:
    root = tk.Tk()
    root.withdraw()
    view = MissionControlView(
        root,
        cast(Any, object()),
        lambda _name: None,
        poll_ms=60_000,
    )
    try:
        assert view.navigation.size() == 15
        assert set(view.pages) == set(MissionControlView.TAB_TITLES)
        assert "CODEX SUPERVISOR" in view.pages
        assert "SELF-REPAIR" in view.pages
        assert "EXPERIENCE KB" in view.pages
        assert "SICUREZZA / HUMAN GATE" in view.pages
    finally:
        view.close()
        root.destroy()


def _buttons(widget: tk.Misc) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for child in widget.winfo_children():
        if child.winfo_class() == "TButton":
            found[str(child.cget("text"))] = child
        found.update(_buttons(child))
    return found


def test_mission_control_critical_buttons_reach_real_controller_methods(
    monkeypatch,
) -> None:
    calls: list[str] = []

    class Controller:
        def workflow_preview(self, goal: str) -> dict[str, object]:
            calls.append(f"preview:{goal}")
            return {"workflow_id": "custom", "agent_id": "AUTO"}

        def workflow_templates(self) -> list[dict[str, object]]:
            return []

        def stop_workflow(self, run_id: str) -> dict[str, object]:
            calls.append(f"stop:{run_id}")
            return {"status": "STOPPED"}

        def resume_workflow(self, run_id: str) -> dict[str, object]:
            calls.append(f"resume:{run_id}")
            return {"status": "COMPLETED"}

        def retry_workflow(self, run_id: str) -> dict[str, object]:
            calls.append(f"retry:{run_id}")
            return {"status": "COMPLETED"}

        def create_agent_from_chat(self, goal: str) -> dict[str, object]:
            calls.append(f"create:{goal}")
            return {"status": "VERIFIED"}

        def test_agent(self, agent_id: str) -> dict[str, object]:
            calls.append(f"test:{agent_id}")
            return {"status": "PASS"}

        def benchmark_agent(self, agent_id: str) -> dict[str, object]:
            calls.append(f"benchmark:{agent_id}")
            return {"status": "PASS"}

        def repair_agent(self, agent_id: str) -> dict[str, object]:
            calls.append(f"repair:{agent_id}")
            return {"status": "NO_REPAIR_NEEDED"}

        def duplicate_agent(self, agent_id: str) -> dict[str, object]:
            calls.append(f"duplicate:{agent_id}")
            return {"status": "VERIFIED"}

        def disable_agent(self, agent_id: str) -> dict[str, object]:
            calls.append(f"disable:{agent_id}")
            return {"status": "DISABLED"}

        def agent_details(self, agent_id: str) -> dict[str, object]:
            calls.append(f"details:{agent_id}")
            return {"name": "Test", "capabilities": [], "tools": []}

        def supervisor_stop(self) -> dict[str, object]:
            calls.append("supervisor-stop")
            return {"status": "STOPPED"}

        def supervisor_recover(self) -> dict[str, object]:
            calls.append("supervisor-recover")
            return {"status": "IDLE"}

        def full_diagnostic(self) -> dict[str, object]:
            calls.append("diagnostic")
            return {"status": "PASS", "markdown": "report.md"}

        def safe_auto_fix(self) -> dict[str, object]:
            calls.append("safe-fix")
            return {"status": "PASS", "actions": []}

        def recover_product_runs(self) -> dict[str, object]:
            calls.append("recover")
            return {"status": "PASS"}

        def real_action_details(self, action_id: str) -> dict[str, object]:
            calls.append(f"action-details:{action_id}")
            return {
                "action_id": action_id,
                "target": "sandbox.txt",
                "plan_hash": "abc123",
            }

        def approve_real_action(
            self,
            action_id: str,
            *,
            user_confirmation_event: str,
            plan_hash: str,
        ) -> dict[str, object]:
            calls.append(
                f"approve:{action_id}:{plan_hash}:{user_confirmation_event}"
            )
            return {"status": "APPROVED"}

        def reject_real_action(self, action_id: str) -> dict[str, object]:
            calls.append(f"reject:{action_id}")
            return {"status": "SAFE_ABORT"}

        def freeze_real_action(self, action_id: str) -> dict[str, object]:
            calls.append(f"freeze:{action_id}")
            return {"status": "FROZEN"}

        def execute_real_action(self, action_id: str) -> dict[str, object]:
            calls.append(f"execute:{action_id}")
            return {"status": "COMPLETED"}

        def stop_real_action(self, action_id: str) -> dict[str, object]:
            calls.append(f"action-stop:{action_id}")
            return {"status": "SAFE_ABORT"}

        def rollback_real_action(self, action_id: str) -> dict[str, object]:
            calls.append(f"rollback:{action_id}")
            return {"status": "ROLLED_BACK"}

    root = tk.Tk()
    root.withdraw()
    view = MissionControlView(
        root,
        cast(Any, Controller()),
        lambda name: calls.append(f"navigate:{name}"),
        poll_ms=60_000,
    )
    view._background = lambda _name, action: action()  # type: ignore[method-assign]
    monkeypatch.setattr("lco.gui.mission_control.messagebox.askyesno", lambda *args, **kwargs: True)
    try:
        view.task_goal.set("analizza i dati")
        _buttons(view.pages["NUOVO TASK"])["PREPARA PIANO"].invoke()

        view.activity_tree.insert("", "end", iid="run-1", values=("task",))
        view.activity_tree.selection_set("run-1")
        activity_buttons = _buttons(view.pages["ATTIVITÀ IN CORSO"])
        activity_buttons["STOP"].invoke()
        activity_buttons["RIPRENDI"].invoke()
        activity_buttons["RIPROVA"].invoke()

        view.agent_tree.insert("", "end", iid="agent-1", values=("Agent",))
        view.agent_tree.selection_set("agent-1")
        view.agent_goal.set("crea agente locale")
        agent_buttons = _buttons(view.pages["AGENTI"])
        for label in (
            "CREA AGENTE DA CHAT",
            "TESTA SELEZIONATO",
            "BENCHMARK",
            "RIPARA SAFE",
            "DUPLICA",
            "DISABILITA",
            "DETTAGLI",
        ):
            agent_buttons[label].invoke()

        supervisor_buttons = _buttons(view.pages["CODEX SUPERVISOR"])
        supervisor_buttons["STOP"].invoke()
        supervisor_buttons["RICONCILIA"].invoke()
        diagnostic_buttons = _buttons(view.pages["LOG / DIAGNOSTICA"])
        diagnostic_buttons["DIAGNOSTICA COMPLETA"].invoke()
        diagnostic_buttons["AUTO-FIX SAFE"].invoke()
        _buttons(view.pages["BACKUP / RECOVERY"])["RICONCILIA STATO"].invoke()

        view.action_tree.insert("", "end", iid="action-1", values=("action-1",))
        view.action_tree.selection_set("action-1")
        security_buttons = _buttons(view.pages["SICUREZZA / HUMAN GATE"])
        for label in ("APPROVA", "RIFIUTA", "FREEZE", "ESEGUI", "STOP", "ROLLBACK"):
            security_buttons[label].invoke()

        assert {
            "preview:analizza i dati",
            "stop:run-1",
            "resume:run-1",
            "retry:run-1",
            "create:crea agente locale",
            "test:agent-1",
            "benchmark:agent-1",
            "repair:agent-1",
            "duplicate:agent-1",
            "disable:agent-1",
            "details:agent-1",
            "supervisor-stop",
            "supervisor-recover",
            "diagnostic",
            "safe-fix",
            "recover",
            "action-details:action-1",
            "approve:action-1:abc123:mission-control-explicit-click",
            "reject:action-1",
            "freeze:action-1",
            "execute:action-1",
            "action-stop:action-1",
            "rollback:action-1",
        }.issubset(calls)
    finally:
        view.close()
        root.destroy()
