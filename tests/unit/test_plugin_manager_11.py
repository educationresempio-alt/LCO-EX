from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from lco.openclaw.capabilities import default_capabilities
from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.core.models import TaskRequest
from lco.plugins import (
    CapabilityBinding,
    DynamicCapabilityRegistry,
    PluginError,
    PluginManager,
    PluginState,
    official_plugin_packages,
)


def _manager(tmp_path: Path) -> PluginManager:
    return PluginManager(
        tmp_path / "plugins", native_definitions=default_capabilities()
    )


def _capability_id(intent: str) -> str:
    return next(
        item.capability_id for item in default_capabilities() if intent in item.intents
    )


def test_official_fixture_installs_disabled_then_enables_and_persists(
    tmp_path: Path,
) -> None:
    manager = _manager(tmp_path)
    fixture = official_plugin_packages()[0]["manifest"]
    analyzed = manager.installer.analyze(
        next(
            item["path"]
            for item in official_plugin_packages()
            if item["manifest"]["plugin_id"] == fixture["plugin_id"]
        )
    )
    assert analyzed.state == PluginState.REVIEW_REQUIRED
    installed = manager.install_official(
        fixture["plugin_id"], fixture["permissions"]["requested"]
    )
    assert installed.state == PluginState.INSTALLED_DISABLED
    enabled = manager.installer.enable(fixture["plugin_id"])
    manager.refresh_bindings()
    assert enabled.state == PluginState.ENABLED
    assert (
        manager.installer.registry.get(fixture["plugin_id"]).state
        == PluginState.ENABLED
    )
    selected = manager.capabilities.select(
        _capability_id("CREATE_TEXT_FILE"),
        granted_permissions=enabled.approved_permissions,
    )
    assert selected is not None and selected.plugin_id == fixture["plugin_id"]


def test_disable_removes_plugin_binding_and_native_fallback_remains(
    tmp_path: Path,
) -> None:
    manager = _manager(tmp_path)
    fixture = official_plugin_packages()[0]["manifest"]
    manager.install_official(fixture["plugin_id"], fixture["permissions"]["requested"])
    manager.installer.enable(fixture["plugin_id"])
    manager.refresh_bindings()
    assert manager.capabilities.select(
        _capability_id("CREATE_TEXT_FILE"),
        granted_permissions=fixture["permissions"]["requested"],
    ).provider.startswith("plugin:")
    manager.installer.disable(fixture["plugin_id"])
    manager.refresh_bindings()
    assert (
        manager.capabilities.select(_capability_id("CREATE_TEXT_FILE")).provider
        == "native"
    )


def test_remove_preserves_rollback_copy_and_user_files_are_out_of_scope(
    tmp_path: Path,
) -> None:
    manager = _manager(tmp_path)
    fixture = official_plugin_packages()[1]["manifest"]
    manager.install_official(fixture["plugin_id"], fixture["permissions"]["requested"])
    record = manager.installer.remove(fixture["plugin_id"])
    assert record.state == PluginState.REMOVED
    assert Path(record.rollback_snapshot).is_dir()
    assert not Path(record.package_path).exists()


def test_checksum_and_unknown_license_are_rejected(tmp_path: Path) -> None:
    package = next(item["path"] for item in official_plugin_packages())
    copy = tmp_path / "copy"
    shutil.copytree(package, copy)
    (copy / "README.md").write_text("changed", encoding="utf-8")
    with pytest.raises(PluginError, match="checksum"):
        _manager(tmp_path).installer.analyze(copy)
    raw = json.loads((package / "plugin.json").read_text(encoding="utf-8"))
    raw["license"] = "Mystery"
    (copy / "README.md").write_text(
        (package / "README.md").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (copy / "plugin.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(PluginError, match="license"):
        _manager(tmp_path).installer.analyze(copy)


def test_scanner_rejects_shell_and_undeclared_network(tmp_path: Path) -> None:
    package = next(item["path"] for item in official_plugin_packages())
    copy = tmp_path / "unsafe"
    shutil.copytree(package, copy)
    (copy / "src" / "unsafe.py").write_text(
        "import subprocess\nsubprocess.run(['cmd'])\n", encoding="utf-8"
    )
    raw = json.loads((copy / "plugin.json").read_text(encoding="utf-8"))
    raw["checksum"] = ""
    from lco.plugins.manager import _package_digest

    raw["checksum"] = "sha256:" + _package_digest(copy)
    (copy / "plugin.json").write_text(json.dumps(raw), encoding="utf-8")
    record = _manager(tmp_path).installer.analyze(copy)
    assert record.state == PluginState.REJECTED
    assert record.tests["scan"]["risk"] in {"HIGH", "CRITICAL"}


def test_dynamic_registry_selects_local_low_cost_binding_and_respects_permissions() -> (
    None
):
    registry = DynamicCapabilityRegistry()
    registry.register(
        CapabilityBinding("cap", "cloud", "x", cost=3, privacy="CLOUD", priority=30)
    )
    registry.register(
        CapabilityBinding(
            "cap",
            "local",
            "y",
            cost=0,
            privacy="LOCAL",
            priority=20,
            required_permissions=("filesystem_read",),
        )
    )
    assert registry.select("cap").provider == "cloud"
    assert (
        registry.select("cap", granted_permissions=("filesystem_read",)).provider
        == "cloud"
    )
    assert (
        registry.select(
            "cap", mode="LOCAL_ONLY", granted_permissions=("filesystem_read",)
        ).provider
        == "local"
    )
    assert registry.select("cap", mode="BINDING:missing") is None


def test_sandbox_is_lco_owned_and_network_denied(tmp_path: Path) -> None:
    result = _manager(tmp_path).installer.sandbox_health()
    assert result["status"] == "PASS"
    assert result["network_enabled"] is False
    assert result["os_isolation"] == "PROCESS_ISOLATION_ONLY"


def test_marketplace_exposes_three_official_plugins_and_fifteen_capabilities() -> None:
    items = official_plugin_packages()
    assert {item["manifest"]["plugin_id"] for item in items} == {
        "lco-filesystem-essentials",
        "lco-documents-essentials",
        "lco-web-read-only",
    }
    assert sum(len(item["manifest"]["capabilities"]) for item in items) >= 15


def test_router_uses_enabled_plugin_binding_for_real_csv_creation(
    tmp_path: Path,
) -> None:
    app = build_application(
        ApplicationConfig(
            persistence_dir=tmp_path / "state",
            log_dir=tmp_path / "logs",
            workspace=tmp_path,
        )
    )
    manager = app.plugin_manager
    assert manager is not None
    fixture = next(
        item
        for item in manager.marketplace()
        if item["plugin_id"] == "lco-documents-essentials"
    )
    manager.install_official(fixture["plugin_id"], fixture["permissions"]["requested"])
    manager.installer.enable(fixture["plugin_id"])
    manager.refresh_bindings()
    result = app.handlers.resolve("openclaw_capability_router")(
        TaskRequest(
            task_id="plugin-real",
            title="crea una tabella CSV con i giorni della settimana",
            metadata={"plugin_permissions": fixture["permissions"]["requested"]},
        )
    )
    assert result.status.value == "COMPLETED"
    assert result.output["capability_binding"]["plugin_id"] == fixture["plugin_id"]
    assert (tmp_path / "giorni_della_settimana.csv").is_file()
