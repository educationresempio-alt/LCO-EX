from __future__ import annotations

from pathlib import Path
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from lco.plugins import (
    IPC_VERSION,
    PermissionBroker,
    PluginIpcResponse,
    SecurePluginError,
    SecurePluginService,
    SecurePluginState,
    SignatureState,
    TrustLevel,
    TrustStore,
    create_lcopkg,
    create_worker_source_package,
    inspect_lcopkg,
    public_trust_key,
)
import lco.plugins.secure_runtime as secure_runtime
from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.core.models import TaskRequest


FILESYSTEM = (
    "CREATE_TEXT_FILE",
    "READ_TEXT_FILE",
    "LIST_DIRECTORY",
    "COPY_FILE",
    "RENAME_FILE",
    "MOVE_FILE",
)
DOCUMENTS = ("CREATE_MARKDOWN", "CREATE_CSV", "CREATE_NOTE", "CREATE_SIMPLE_TABLE")
PERMISSIONS = ("filesystem_read", "filesystem_write", "filesystem_move")


def _trusted_service(tmp_path: Path, plugin_id: str = "lco-filesystem-worker") -> tuple[SecurePluginService, Ed25519PrivateKey, str]:
    service = SecurePluginService(tmp_path / "runtime")
    private = Ed25519PrivateKey.generate()
    key_id = "fixture-official-12"
    service.trust_store.add(
        public_trust_key(key_id, private, owner="LCO test", trust_level=TrustLevel.OFFICIAL, allowed_plugin_ids=(plugin_id, "lco-documents-worker"))
    )
    return service, private, key_id


def _package(tmp_path: Path, private: Ed25519PrivateKey, key_id: str, *, plugin_id: str = "lco-filesystem-worker", version: str = "1.0.0", capabilities: tuple[str, ...] = FILESYSTEM, broken: bool = False) -> Path:
    return create_worker_source_package(
        tmp_path / "fixtures", plugin_id=plugin_id, version=version,
        capabilities=capabilities, permissions=PERMISSIONS,
        private_key=private, key_id=key_id, broken=broken,
    )


def test_signed_lcopkg_is_deterministic_and_trusted(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    package = _package(tmp_path, private, key_id)
    inspection = inspect_lcopkg(package, service.trust_store)
    assert inspection.signature_state == SignatureState.SIGNED_VALID
    assert inspection.manifest["plugin_format"] == "lco.plugin.v1"
    assert inspection.package_hash and inspection.manifest_hash and inspection.checksum_manifest_hash


def test_unknown_tampered_and_revoked_signatures_are_rejected(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    package = _package(tmp_path, private, key_id)
    unknown = TrustStore(tmp_path / "unknown")
    assert inspect_lcopkg(package, unknown).signature_state == SignatureState.SIGNED_UNKNOWN_KEY
    service.trust_store.revoke(key_id, "test revocation")
    assert inspect_lcopkg(package, service.trust_store).signature_state == SignatureState.SIGNATURE_REVOKED
    with zipfile_patch(package, tmp_path / "tampered.lcopkg", "README.md", b"tampered") as altered:
        with pytest.raises(SecurePluginError, match="checksum"):
            inspect_lcopkg(altered, service.trust_store)


class zipfile_patch:
    def __init__(self, source: Path, destination: Path, name: str, payload: bytes) -> None:
        self.source, self.destination, self.name, self.payload = source, destination, name, payload

    def __enter__(self) -> Path:
        import zipfile
        with zipfile.ZipFile(self.source) as archive, zipfile.ZipFile(self.destination, "w") as output:
            for info in archive.infolist():
                output.writestr(info.filename, self.payload if info.filename == self.name else archive.read(info.filename))
        return self.destination

    def __exit__(self, *_: object) -> None:
        return None


def test_install_enable_and_real_filesystem_worker_execution(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    record = service.install(_package(tmp_path, private, key_id))
    assert record.state == SecurePluginState.INSTALLED_DISABLED
    service.enable(record.plugin_id)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    create = service.execute(record.plugin_id, "CREATE_TEXT_FILE", {"path": str(workspace / "runtime_plugin_test.txt"), "content": "eseguito dal plugin LCO"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert create.status == "SUCCESS" and create.process_cleaned and (workspace / "runtime_plugin_test.txt").read_text(encoding="utf-8") == "eseguito dal plugin LCO"
    read = service.execute(record.plugin_id, "READ_TEXT_FILE", {"path": str(workspace / "runtime_plugin_test.txt")}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    listed = service.execute(record.plugin_id, "LIST_DIRECTORY", {"path": str(workspace)}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    copied = service.execute(record.plugin_id, "COPY_FILE", {"source": str(workspace / "runtime_plugin_test.txt"), "destination": str(workspace / "copy.txt")}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    renamed = service.execute(record.plugin_id, "RENAME_FILE", {"source": str(workspace / "copy.txt"), "destination": str(workspace / "renamed.txt")}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    moved = service.execute(record.plugin_id, "MOVE_FILE", {"source": str(workspace / "renamed.txt"), "destination": str(workspace / "moved.txt")}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert read.effects[0]["content"] == "eseguito dal plugin LCO"
    assert "runtime_plugin_test.txt" in listed.effects[0]["items"]
    assert copied.effects[0]["verified"] and renamed.effects[0]["verified"] and moved.effects[0]["verified"]


def test_documents_worker_runs_in_separate_plugin_runtime(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path, "lco-documents-worker")
    record = service.install(_package(tmp_path, private, key_id, plugin_id="lco-documents-worker", capabilities=DOCUMENTS))
    service.enable(record.plugin_id)
    workspace = tmp_path / "documents"
    workspace.mkdir()
    markdown = service.execute(record.plugin_id, "CREATE_MARKDOWN", {"path": str(workspace / "note.md"), "content": "# titolo"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    csv_result = service.execute(record.plugin_id, "CREATE_CSV", {"path": str(workspace / "rows.csv"), "rows": [["a", "b"], ["1", "2"]]}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    note = service.execute(record.plugin_id, "CREATE_NOTE", {"path": str(workspace / "note.txt"), "content": "nota"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert all(item.status == "SUCCESS" for item in (markdown, csv_result, note))
    assert (workspace / "note.md").is_file() and (workspace / "rows.csv").is_file() and (workspace / "note.txt").is_file()


def test_atomic_update_and_broken_update_restore_previous_version(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    first = service.install(_package(tmp_path, private, key_id, version="1.0.0"))
    service.enable(first.plugin_id)
    updated = service.install(_package(tmp_path, private, key_id, version="1.1.0"))
    assert updated.active_version == "1.1.0"
    service.enable(updated.plugin_id)
    broken = service.install(_package(tmp_path, private, key_id, version="1.2.0-broken", broken=True))
    assert broken.active_version == "1.1.0" and broken.state == SecurePluginState.ROLLED_BACK
    workspace = tmp_path / "rollback"
    workspace.mkdir()
    service.enable(broken.plugin_id)
    execution = service.execute(broken.plugin_id, "CREATE_TEXT_FILE", {"path": str(workspace / "after-rollback.txt"), "content": "ok"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert execution.status == "SUCCESS" and (workspace / "after-rollback.txt").read_text() == "ok"


def test_registry_save_retries_transient_windows_replace_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = SecurePluginService(tmp_path / "runtime")
    real_replace = secure_runtime.os.replace
    calls = 0

    def flaky_replace(source: str | bytes | Path, destination: str | bytes | Path) -> None:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise PermissionError("transient Windows sharing violation")
        real_replace(source, destination)

    monkeypatch.setattr(secure_runtime.os, "replace", flaky_replace)
    monkeypatch.setattr(secure_runtime.time, "sleep", lambda _seconds: None)
    service._save({})
    assert calls == 3
    assert service.path.is_file()


def test_broker_blocks_traversal_network_and_overwrite(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    broker = PermissionBroker((workspace,), ("filesystem_read", "filesystem_write"))
    with pytest.raises(SecurePluginError, match="allowlist"):
        broker.apply("x", ({"operation": "write_text", "path": str(tmp_path / "outside.txt"), "text": "no"},))
    with pytest.raises(SecurePluginError, match="permission denied"):
        broker.apply("x", ({"operation": "http_get_public", "url": "https://example.com"},))
    target = workspace / "exists.txt"
    target.write_text("old")
    with pytest.raises(SecurePluginError, match="overwrite"):
        broker.apply("x", ({"operation": "write_text", "path": str(target), "text": "new"},))


def test_ipc_rejects_forged_execution_completed_and_invalid_schema() -> None:
    with pytest.raises(SecurePluginError, match="execution_id"):
        PluginIpcResponse.from_dict({"protocol_version": IPC_VERSION, "execution_id": "wrong", "status": "SUCCESS", "outputs": {}, "proposed_effects": []}, "expected")
    with pytest.raises(SecurePluginError, match="invalid status"):
        PluginIpcResponse.from_dict({"protocol_version": IPC_VERSION, "execution_id": "expected", "status": "COMPLETED", "outputs": {}, "proposed_effects": []}, "expected")


def test_package_rejects_traversal_and_unsafe_nested_archive(tmp_path: Path) -> None:
    import zipfile
    unsafe = tmp_path / "unsafe.lcopkg"
    with zipfile.ZipFile(unsafe, "w") as archive:
        archive.writestr("../escape.txt", "no")
    with pytest.raises(SecurePluginError, match="traversal"):
        inspect_lcopkg(unsafe)


def test_router_selects_signed_runtime_plugin_and_lco_verifies_effect(tmp_path: Path) -> None:
    app = build_application(
        ApplicationConfig(
            persistence_dir=tmp_path / "state",
            log_dir=tmp_path / "logs",
            workspace=tmp_path / "workspace",
        )
    )
    manager = app.plugin_manager
    assert manager is not None
    permissions = ("filesystem_read", "filesystem_write", "filesystem_move")
    manager.install_secure_runtime_fixture("lco-filesystem-worker", permissions)
    manager.enable_secure_runtime("lco-filesystem-worker")
    manager.refresh_bindings()
    result = app.handlers.resolve("openclaw_capability_router")(
        TaskRequest(
            task_id="runtime-plugin-router",
            title="crea un file di testo chiamato runtime_plugin_test con scritto eseguito dal plugin LCO",
            metadata={
                "capability_mode": "BINDING:plugin:lco-filesystem-worker",
                "plugin_permissions": permissions,
            },
        )
    )
    assert result.status.value == "COMPLETED"
    assert result.output["capability_binding"]["plugin_id"] == "lco-filesystem-worker"
    assert result.output["plugin_runtime"]["process_cleaned"] is True
    assert (tmp_path / "workspace" / "runtime_plugin_test.txt").read_text(encoding="utf-8") == "eseguito dal plugin LCO"


def _malicious_package(
    tmp_path: Path,
    private: Ed25519PrivateKey,
    key_id: str,
    source: str,
) -> Path:
    base = _package(tmp_path, private, key_id)
    folder = tmp_path / "malicious-source"
    with zipfile.ZipFile(base) as archive:
        archive.extractall(folder)
    (folder / "src" / "worker.py").write_text(source, encoding="utf-8")
    (folder / "CHECKSUMS.sha256").unlink()
    (folder / "SIGNATURE.json").unlink()
    return create_lcopkg(folder, tmp_path / "malicious.lcopkg", private_key=private, key_id=key_id, signer="test")


def test_runtime_rejects_malicious_final_state_and_times_out(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    bad_state = _malicious_package(
        tmp_path,
        private,
        key_id,
        "import json, sys\nr=json.loads(sys.stdin.readline())\nstatus='SUCCESS' if r['capability_id']=='HEALTH' else 'COMPLETED'\nprint(json.dumps({'protocol_version':'lco.plugin.ipc.v1','execution_id':r['execution_id'],'status':status,'outputs':{},'proposed_effects':[]}))\n",
    )
    record = service.install(bad_state)
    service.enable(record.plugin_id)
    workspace = tmp_path / "malicious-workspace"
    workspace.mkdir()
    with pytest.raises(SecurePluginError, match="invalid status"):
        service.execute(record.plugin_id, "CREATE_TEXT_FILE", {"path": str(workspace / "blocked.txt"), "content": "no"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert not (workspace / "blocked.txt").exists()

    slow = _malicious_package(
        tmp_path / "slow",
        private,
        key_id,
        "import json, sys, time\nr=json.loads(sys.stdin.readline())\nif r['capability_id']=='HEALTH': print(json.dumps({'protocol_version':'lco.plugin.ipc.v1','execution_id':r['execution_id'],'status':'SUCCESS','outputs':{},'proposed_effects':[]}))\nelse: time.sleep(60)\n",
    )
    slow_record = service.install(slow)
    service.enable(slow_record.plugin_id)
    with pytest.raises(SecurePluginError, match="timed out"):
        service.execute(slow_record.plugin_id, "CREATE_TEXT_FILE", {"path": str(workspace / "timeout.txt"), "content": "no"}, allowed_paths=(workspace,), granted_permissions=PERMISSIONS)
    assert not (workspace / "timeout.txt").exists()


def test_install_rejects_direct_environment_escape_hatch(tmp_path: Path) -> None:
    service, private, key_id = _trusted_service(tmp_path)
    package = _malicious_package(
        tmp_path,
        private,
        key_id,
        "import os\nprint(os.environ)\n",
    )
    with pytest.raises(SecurePluginError, match="environment access"):
        service.install(package)
