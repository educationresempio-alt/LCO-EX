from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import tkinter as tk

from lco.gui.assistants_view import AssistantsView


class _FakeController:
    def __init__(self) -> None:
        self.calls: list[tuple[object, ...]] = []

    def run(self, objective: str, *, handler: str | None = None, mode: str | None = None, capability_confirmation: bool | None = None, metadata: dict[str, object] | None = None) -> SimpleNamespace:  # noqa: E501
        self.calls.append((objective, handler, mode, capability_confirmation, metadata))
        return SimpleNamespace(success=True, result="ok")


def test_assistants_view_opens_on_lco_ai_and_hides_advanced_details(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    tk_root.update_idletasks()
    assert view.notebook.tab(view.chat_tab, "text") == "LCO AI"
    assert view.notebook.select() == str(view.chat_tab)
    assert not view.technical_frame.grid_info()
    assert not view.summary_frame.grid_info()
    view.toggle_technical_details()
    tk_root.update_idletasks()
    assert view.technical_frame.grid_info()
    view.toggle_technical_details()
    tk_root.update_idletasks()
    assert not view.technical_frame.grid_info()


def test_assistant_draft_inference_asks_for_missing_folder(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    draft = view._draft_from_message("Controlla la cartella SURF e prepara un riepilogo")
    assert draft.question == "Posso cercare automaticamente la cartella surf oppure puoi selezionarla."
    view._attachments.append(str(tmp_path))
    draft_with_attachment = view._draft_from_message(
        "Controlla la cartella SURF e prepara un riepilogo"
    )
    assert draft_with_attachment.question == ""
    assert str(tmp_path) in draft_with_attachment.folders


def test_assistant_draft_inference_prefers_browser_for_domains(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    draft = view._draft_from_message("Apri https://example.org e riassumi la pagina")
    assert draft.mode == "browser"
    assert "example.org" in draft.domains[0]
    assert "open_public_url" in draft.actions


def test_assistant_draft_inference_opens_chrome_without_folder_fallback(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "calderone").mkdir()
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    view._attachments.append(str(desktop))
    draft = view._draft_from_message("mi apri chrome?")

    assert draft.intent == "open_application"
    assert draft.question == ""
    assert draft.summary.startswith("Certo")
    assert "chrome" in draft.summary.casefold()
    assert "calderone" not in draft.summary.casefold()
    assert "open_public_url" in draft.actions


def test_assistant_summary_autostarts_immediate_browser_tasks(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, controller=_FakeController(), store=tmp_path / "assistants")
    draft = view._draft_from_message("mi apri chrome?")

    view._show_conversation_summary(draft)
    tk_root.update()
    tk_root.update_idletasks()

    assert draft.intent == "open_application"
    assert "Dettagli tecnici" not in view.summary_text.get("1.0", "end")
    assert view.agent_status.get() == "LCO AI sta eseguendo il lavoro richiesto..."
    assert len(view.controller.calls) == 1
    assert view.controller.calls[0][1] == "openclaw_capability_router"


def test_assistant_new_web_search_does_not_reuse_open_application_context(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "calderone").mkdir()
    view = AssistantsView(tk_root, controller=_FakeController(), store=tmp_path / "assistants")
    view._attachments.append(str(desktop))

    first = view._draft_from_message("aprimi chrome")
    view._show_conversation_summary(first)

    second = view._draft_from_message("mi fai una ricerca su wikipedia sui pipistrelli?")

    assert first.intent == "open_application"
    assert second.intent == "web_search"
    assert second.task_request is not None
    assert "calderone" not in second.summary.casefold()
    assert "apro chrome" not in second.summary.casefold()


def test_assistant_draft_inference_general_chat_is_cordial_and_taskless(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    draft = view._draft_from_message("ciao, cosa sai fare?")

    assert draft.intent == "chat"
    assert draft.task_request is None
    assert draft.question == ""
    assert draft.summary.startswith("Certo")
    assert "calderone" not in draft.summary.casefold()


def test_assistant_preview_resolves_calderone_folder_and_sets_folder_controls(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "calderone").mkdir()
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    view._attachments.append(str(desktop))

    draft = view.conversation.preview(
        "Controlla cosa c'è nella cartella sul Desktop di nome calderone.",
        attachments=tuple(view._attachments),
    )
    view._show_conversation_summary(draft)

    assert draft.question == ""
    assert draft.intent == "inspect_folder"
    assert draft.task_request is not None
    assert "Ho trovato la cartella" in draft.summary
    assert view.summary_primary_button.cget("text") == "Avvia controllo"
    assert view.summary_secondary_button.cget("text") == "Seleziona un'altra cartella"
    assert view.agent_status.get() == "Cartella trovata"


def test_assistant_follow_up_uses_active_folder_without_research(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    (desktop / "calderone").mkdir()
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    view._attachments.append(str(desktop / "calderone"))
    initial = view.conversation.ingest(
        "Controlla cosa c'è nella cartella sul Desktop di nome calderone.",
        attachments=tuple(view._attachments),
    )
    view._show_conversation_summary(initial)
    follow_up = view.conversation.preview("Descrivimi i file.", attachments=tuple(view._attachments))

    assert follow_up.question == ""
    assert follow_up.intent == "inspect_folder"
    assert follow_up.acquired_information["active_resource_path"] == initial.acquired_information["active_resource_path"]
    assert follow_up.acquired_information["active_task"] == "describe_files"


def test_stale_conversation_callback_cannot_replace_current_request(
    tk_root: tk.Tk, tmp_path: Path
) -> None:
    view = AssistantsView(tk_root, store=tmp_path / "assistants")
    old = view.conversation.preview("cosa puoi fare realmente?")
    view._conversation_request_id = 2
    view._queue.put(("conversation", (1, old)))
    view._poll()
    tk_root.update_idletasks()
    assert view.current_draft is None
    assert view._conversation_request_id == 2
