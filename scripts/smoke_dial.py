"""Exercise an installed LCO wheel, isolated from the user's saved work."""
import os
import tempfile
import time
import tkinter as tk
from pathlib import Path

from lco import __version__
from lco.application.config import ApplicationConfig
from lco.gui.controller import GuiController
from lco.gui.main_window import MainWindow


def main():
    scratch = Path(tempfile.mkdtemp(prefix="lco-gui-"))
    os.chdir(scratch)
    os.environ["LCO_DATA_DIR"] = str(scratch)
    os.environ["LCO_WORKSPACE"] = str(scratch / "workspace")
    os.environ.pop("LCO_APP_CONFIG_PATH", None)
    root = tk.Tk()
    root.withdraw()
    errors = []
    root.report_callback_exception = lambda *exc: errors.append(exc[1])
    app = MainWindow(root, GuiController(config=ApplicationConfig.runtime()))
    view = app.mission_control
    view._show_page("SISTEMA / PC")
    start = time.monotonic()
    stamps = set()
    try:
        while time.monotonic() - start < 45:
            root.update()
            if errors:
                raise errors[0]
            system = view._snapshot.get("system", {})
            if system.get("timestamp"):
                stamps.add(system["timestamp"])
            if len(stamps) >= 2:
                info = system["dial"]
                assert any(x["name"] == "LCO" for x in info["agents"])
                for key in info["temperatures"]:
                    assert "°C" in view.thermal_labels[key].get()
                print(__version__, "GUI OK", len(stamps), "samples", sorted(info["temperatures"]))
                return
            time.sleep(0.05)
        raise TimeoutError("Mission Control did not refresh twice")
    finally:
        app.close()


if __name__ == "__main__":
    main()
