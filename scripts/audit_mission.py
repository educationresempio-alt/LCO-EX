"""Local A41 inventory and Tk wiring audit. Does not launch tasks or inspect user files."""

from __future__ import annotations

import platform
import shutil
import sys
import tkinter as tk
from datetime import UTC, datetime
from tkinter import ttk

from golden_a41 import (
    REQUIRED_AUDITS,
    REQUIRED_TABS,
    ROOT,
    GuiController,
    MissionControlView,
    _config,
    _write_json,
)


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def main():
    stamp = datetime.now(UTC)
    directory = ROOT / "artifacts" / "audit" / stamp.strftime("%Y%m%dT%H%M%S%f")
    directory.mkdir(parents=True, exist_ok=False)
    controller = GuiController(config=_config(directory))
    data = controller.system_metrics()
    inventory = {key: value for key, value in data.items() if key != "dial"}
    inventory.update(
        os=platform.system(),
        os_release=platform.release(),
        arch=platform.machine(),
        python=sys.version.split()[0],
        tk=tk.TkVersion,
        sensors=sorted(data.get("dial", {}).get("temperatures", {})),
        tools={
            name: bool(shutil.which(name))
            for name in ("codex", "qwen", "ollama", "nvidia-smi")
        },
    )
    root = tk.Tk()
    root.withdraw()
    view = MissionControlView(root, controller, lambda _: None)
    pages = {}
    missing = []
    try:
        for name, frame in view.pages.items():
            elements = list(widgets(frame))
            buttons = [w for w in elements if isinstance(w, (tk.Button, ttk.Button))]
            pages[name] = {
                "widgets": len(elements),
                "buttons": [str(w.cget("text")) for w in buttons],
            }
            if not elements:
                missing.append(name)
            for button in buttons:
                if not button.cget("command") and not button.bind("<Button-1>"):
                    missing.append(f"{name} / {button.cget('text')}")
        missing.extend(sorted(REQUIRED_TABS.symmetric_difference(pages)))
        if set(view.thermal_labels) != {"CPU", "GPU", "Scheda madre"}:
            missing.append("temperature")
        if tuple(view.navigation.get(0, "end")) != tuple(view.pages):
            missing.append("ordine navigazione")
    finally:
        view.close()
        root.destroy()
    checks = {
        "LCO_A41_PC_FULL_INVENTORY.json": (
            inventory,
            all(
                data.get(k)
                for k in ("logical_cpus", "ram_total_bytes", "disk_total_bytes")
            ),
        ),
        "LCO_A41_FUNCTIONAL_MAP.json": (pages, set(pages) == REQUIRED_TABS),
        "LCO_A41_UI_GAP_ANALYSIS.json": (
            {
                "missing": missing,
                "scope": "Tk page, navigation and command wiring only",
            },
            not missing,
        ),
    }
    for name, (details, ok) in checks.items():
        status = "PASS" if ok else "FAIL"
        _write_json(
            ROOT / name,
            {
                "schema": REQUIRED_AUDITS[name],
                "created_at": stamp.isoformat(),
                "status": status,
                "details": details,
            },
        )
        print(name, status)
    return int(any(not ok for _, ok in checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
