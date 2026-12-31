from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from pathlib import Path

from lco.application.config import ApplicationConfig

from .controller import GuiController
from .main_window import MainWindow
from .thread_guard import GLOBAL_THREAD_MONITOR


def _icon_path() -> Path | None:
    candidates = (
        Path(sys.executable).resolve().parents[2] / "assets" / "lco.ico",
        Path.cwd() / "assets" / "lco.ico",
        Path(__file__).resolve().parents[3] / "assets" / "lco.ico",
    )
    return next((path for path in candidates if path.is_file()), None)


def _set_app_identity(root: tk.Tk) -> None:
    icon = _icon_path()
    try:
        if icon is not None:
            root.iconbitmap(default=str(icon))
    except Exception:
        pass
    if hasattr(ctypes, "windll"):
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LCO.Alpha")
        except Exception:
            pass


def main() -> int:
    GLOBAL_THREAD_MONITOR.install()
    root = tk.Tk()
    _set_app_identity(root)
    MainWindow(root, GuiController(config=ApplicationConfig.runtime()))
    root.mainloop()
    return 0
