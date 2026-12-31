from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.gui.controller import GuiController


def test_gui_controller_runs_real_engine_and_lists_sessions(tmp_path):
    controller = GuiController(build_application(ApplicationConfig(persistence_dir=tmp_path)))
    result = controller.run("gui smoke", "echo")
    assert result["result"]["status"] == "COMPLETED"
    assert controller.sessions()[0].session_id == result["session_id"]


def test_gui_controller_exports_and_diagnoses(tmp_path):
    controller = GuiController(build_application(ApplicationConfig(persistence_dir=tmp_path)))
    result = controller.run("export smoke")
    target = controller.export_session(result["session_id"], tmp_path / "exports" / "session.json")
    assert target.exists()
    report = controller.diagnostics()
    assert report["status"] == report["health"]["status"]
    assert report["status"] in {"OK", "WARNING"}
    checks = {item["component"]: item for item in report["health"]["checks"]}
    assert checks["LCO CORE"]["status"] == "OK"
    assert checks["CONFIGURATION"]["status"] == "OK"


def test_gui_controller_detail_settings_and_outcome_are_safe(tmp_path):
    controller = GuiController(build_application(ApplicationConfig(persistence_dir=tmp_path, workspace=tmp_path)))
    result = controller.run("detail smoke")
    assert result["outcome"]["status"] == "COMPLETED"
    assert controller.session_detail(result["session_id"])["session"]["session_id"] == result["session_id"]
    settings = controller.settings()
    assert settings["safe_mode"] is True
    assert settings["repository_write"] is False


def test_gui_controller_sessions_tolerate_missing_output(tmp_path):
    controller = GuiController(build_application(ApplicationConfig(persistence_dir=tmp_path)))
    result = controller.run("missing output smoke")
    controller.application.persistence.save(f"result-{result['session_id']}", {"output": None})
    sessions = controller.sessions()
    assert sessions and sessions[0].verification in {"verificata", "non verificata"}
