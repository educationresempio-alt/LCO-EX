"""Executable GUI callback coverage for the plugin lifecycle controls."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.gui.plugin_manager_view import PluginManagerView


def test_plugin_manager_buttons_complete_native_and_runtime_lifecycles(tmp_path: Path) -> None:
    root = tk.Tk()
    root.withdraw()
    try:
        app = build_application(
            ApplicationConfig(
                persistence_dir=tmp_path / "state",
                log_dir=tmp_path / "logs",
                workspace=tmp_path,
            )
        )
        view = PluginManagerView(root, app.plugin_manager)
        view.pack()
        root.update()
        with patch("lco.gui.plugin_manager_view.messagebox.askyesno", return_value=True):
            view.tree.selection_set("lco-filesystem-essentials")
            view.analyze()
            view.install()
            view.enable()
            view.disable()
            view.remove()
            view.tree.selection_set("lco-filesystem-worker")
            view.install_runtime()
            view.enable()
            view.test_runtime()
            assert "verifier=PASS" in view.status.get()
            view.update_runtime()
            view.rollback_runtime()
            view.disable()
            view.test_sandbox()
        assert "Sandbox: PASS" in view.status.get()
    finally:
        root.destroy()
