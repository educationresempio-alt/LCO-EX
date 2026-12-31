from __future__ import annotations

from pathlib import Path

from lco.project import (
    ExternalManifest,
    ExternalProject,
    ExternalProjectProbe,
    ExternalProjectRegistry,
    ExternalProjectWorkspace,
    ExternalServerController,
    FindingStatus,
    ServerHealthObservation,
    ServerSpecification,
    initial_findings,
)


def _project(tmp_path: Path) -> ExternalProject:
    root = tmp_path / "ifep"
    root.mkdir()
    (root / "VERSION.txt").write_text("1.0.17\n", encoding="utf-8")
    (root / "server.py").write_text("# server entrypoint\n", encoding="utf-8")
    (root / "test_server.py").write_text("def test_health(): pass\n", encoding="utf-8")
    (root / "surf_credentials.json").write_text('{"token":"secret"}', encoding="utf-8")
    return ExternalProject("agent-ai-ifep-local", root, "external-windows-application", "unknown")


def test_probe_is_read_only_and_redacts_sensitive_files(tmp_path: Path) -> None:
    project = _project(tmp_path)
    report = ExternalProjectProbe(project).run()
    assert report.version == "1.0.17"
    assert report.test_files == 1
    assert report.excluded_sensitive_files == 1
    assert all("credentials" not in item for item in report.api_indicators)


def test_findings_keep_uac_blocked_and_api_ready(tmp_path: Path) -> None:
    project = _project(tmp_path)
    findings = initial_findings(project, ExternalProjectProbe(project).run())
    assert findings[0].status is FindingStatus.BLOCKED_HUMAN_ACTION
    assert findings[1].status is FindingStatus.READY_FOR_DIAGNOSIS


def test_manifest_is_deterministic_and_reports_changes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    before = ExternalManifest.build(project.root)
    (project.root / "server.py").write_text("changed\n", encoding="utf-8")
    after = ExternalManifest.build(project.root)
    assert ExternalManifest.changed(before, after)["modified"] == ["server.py"]


def test_sanitized_workspace_copy_preserves_hashes_and_excludes_secrets(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    destination = tmp_path / "workspace"
    result = ExternalProjectWorkspace.create_sanitized_copy(
        project.root, destination
    )
    assert result.identical
    assert result.copied_files == 3
    assert result.excluded_files == 1
    assert not (destination / "surf_credentials.json").exists()


def test_registry_round_trip(tmp_path: Path) -> None:
    project = _project(tmp_path)
    registry = ExternalProjectRegistry(tmp_path / "state")
    registry.register(project)
    loaded = registry.load()
    assert loaded[project.project_id]["root"] == str(project.root)


def test_server_specification_is_fixed_to_documented_local_endpoint(tmp_path: Path) -> None:
    spec = ServerSpecification(tmp_path)
    assert spec.health_url == "http://127.0.0.1:8088/api/health"
    assert spec.command()[1:] == ("-m", "uvicorn", "server_api:app", "--host", "127.0.0.1", "--port", "8088")


def test_server_controller_records_three_health_observations(tmp_path: Path, monkeypatch) -> None:
    server = tmp_path / "server"
    server.mkdir()
    (server / "server_api.py").write_text("app = object()\n", encoding="utf-8")
    controller = ExternalServerController(ServerSpecification(server), tmp_path / "state")
    expected = tuple(ServerHealthObservation(i, "PASS", 200, '{"ok":true}', 1.0) for i in range(1, 4))
    monkeypatch.setattr(controller, "health", lambda attempts=3, delay_seconds=0.25: expected if attempts == 3 else expected[:1])

    class Process:
        pid = 42

        @staticmethod
        def poll():
            return None

    monkeypatch.setattr("lco.project.external_project.subprocess.Popen", lambda *args, **kwargs: Process())
    result = controller.start_and_verify(startup_timeout=0.1)
    assert result.status == "CERTIFIED"
    assert result.pid == 42
    assert len(result.health) == 3
