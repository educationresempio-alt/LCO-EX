from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import ttk

from lco.gui.assistants_view import AssistantsView
from lco.gui.assistant_panel import AssistantPanel
from lco.gui.developer_agent_view import DeveloperAgentView


def _widget_strings(widget: tk.Misc) -> list[str]:
    values: list[str] = []
    for child in widget.winfo_children():
        try:
            text = child.cget("text")
        except Exception:
            text = ""
        if isinstance(text, str) and text.strip():
            values.append(text.strip())
        if isinstance(child, ttk.Entry):
            value = child.get().strip()
            if value:
                values.append(value)
        elif isinstance(child, tk.Listbox):
            values.extend(str(child.get(index)).strip() for index in range(child.size()))
        elif isinstance(child, tk.Text):
            value = child.get("1.0", "end").strip()
            if value:
                values.append(value)
        values.extend(_widget_strings(child))
    return values


def test_visible_identity_uses_lco_ai_only(tk_root: tk.Tk, tmp_path: Path) -> None:
    assistant_view = AssistantsView(tk_root, store=tmp_path / "assistants")
    assistant_panel = AssistantPanel(tk_root)
    developer_view = DeveloperAgentView(tk_root, workspace=tmp_path / "workspace")
    visible = _widget_strings(assistant_view) + _widget_strings(assistant_panel) + _widget_strings(developer_view)
    assert any("LCO AI" in item for item in visible)
    assert not any("Gemma" in item or "Ollama" in item for item in visible)
