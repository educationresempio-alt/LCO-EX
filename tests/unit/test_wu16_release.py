import json
from pathlib import Path

import pytest

from lco.application.cli import main
from lco.application.composition import build_application
from lco.application.config import ApplicationConfig, ConfigurationError
from lco.application.handlers import HandlerNotFoundError, HandlerRegistry
from lco.core.models import TaskRequest


def test_default_configuration_is_valid():
    assert ApplicationConfig().validate().application_id == "lco-local"


def test_invalid_configuration_is_rejected():
    with pytest.raises(ConfigurationError):
        ApplicationConfig(retry_limit=-1).validate()


def test_handler_registry_is_explicit_and_deterministic():
    registry = HandlerRegistry()
    registry.register("b", lambda request: request.title)
    registry.register("a", lambda request: request.title)
    assert registry.names() == ("a", "b")
    with pytest.raises(HandlerNotFoundError):
        registry.resolve("missing")


def test_composition_root_persists_between_instances(tmp_path: Path):
    app = build_application(ApplicationConfig(persistence_dir=tmp_path))
    request = TaskRequest(task_id="t1", title="demo", metadata={"handler": "echo"})
    session = app.engine.create_task(request)
    assert app.engine.start_task(session.session_id).status.value == "COMPLETED"
    restored = build_application(ApplicationConfig(persistence_dir=tmp_path))
    assert restored.engine.get_status(session.session_id).state.value == "COMPLETED"


def test_cli_run_status_list_and_recover(tmp_path: Path, capsys):
    config = tmp_path / "config.json"
    ApplicationConfig(persistence_dir=tmp_path).to_json(config)
    assert main(["--config", str(config), "run", "--title", "demo", "--handler", "echo"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "COMPLETED"
    assert main(["--config", str(config), "status", payload["session_id"]]) == 0
    assert payload["session_id"] in capsys.readouterr().out
    assert main(["--config", str(config), "list"]) == 0
    assert payload["session_id"] in capsys.readouterr().out
    assert main(["--config", str(config), "recover"]) == 0


def test_cli_rejects_unknown_handler(tmp_path: Path):
    config = tmp_path / "config.json"
    ApplicationConfig(persistence_dir=tmp_path).to_json(config)
    assert main(["--config", str(config), "run", "--title", "demo", "--handler", "missing"]) == 2


def test_cli_help_is_available(capsys):
    assert main([]) == 0
    assert "run" in capsys.readouterr().out


def test_cli_hardware_status_does_not_require_provider_subcommand(capsys):
    assert main(["hardware", "status"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert "cpu_count" in payload
