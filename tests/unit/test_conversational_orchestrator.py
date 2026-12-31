from __future__ import annotations

import os
from pathlib import Path

from lco.ai.conversation import (
    ConversationIntent,
    ConversationOrchestrator,
    ConversationStatus,
    ResourceResolver,
)
from lco.application.local_actions import KnownFolderResolver


def _orchestrator(tmp_path: Path) -> ConversationOrchestrator:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    return ConversationOrchestrator(
        workspace,
        state_dir=tmp_path / "state",
        resolver=ResourceResolver(workspace, KnownFolderResolver(home=tmp_path)),
    )


def test_conversation_orchestrator_resolves_desktop_folder_and_builds_task(tmp_path: Path) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "calderone").mkdir(parents=True)

    draft = orchestrator.preview("Controllami la cartella sul Desktop chiamata calderone")

    assert draft.intent == ConversationIntent.INSPECT_FOLDER.value
    assert draft.question == ""
    assert draft.task_request is not None
    assert draft.task_request.handler == "openclaw_capability_router"
    assert "LIST_DIRECTORY" in draft.capabilities_required
    assert any(str(tmp_path / "Desktop" / "calderone") == path for path in draft.folders)
    assert "Ho trovato la cartella" in draft.summary


def test_conversation_orchestrator_keeps_previous_context_and_completes_on_follow_up(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "SURF").mkdir(parents=True)

    first = orchestrator.ingest("Controlla la cartella SURF.")
    assert first.question == "Posso cercare automaticamente la cartella surf oppure puoi selezionarla."
    state = orchestrator.state()
    assert state.original_objective == "Controlla la cartella SURF."
    assert state.asked_questions

    second = orchestrator.ingest("È sul Desktop.")
    assert second.question == ""
    assert second.intent == ConversationIntent.INSPECT_FOLDER.value
    assert any(str(tmp_path / "Desktop" / "SURF") == path for path in second.folders)
    assert second.state in {ConversationStatus.ACT, ConversationStatus.PLAN}


def test_conversation_orchestrator_preserves_context_on_non_coherent_reply(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "calderone").mkdir(parents=True)

    orchestrator.ingest("Controlla cosa c'è nella cartella sul Desktop di nome calderone.")
    draft = orchestrator.ingest("bho")

    assert draft.intent == ConversationIntent.INSPECT_FOLDER.value
    assert draft.question == ""
    assert any(str(tmp_path / "Desktop" / "calderone") == path for path in draft.folders)


def test_conversation_orchestrator_opens_browser_without_reusing_folder_context(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "calderone").mkdir(parents=True)

    orchestrator.ingest("Controlla cosa c'è nella cartella sul Desktop di nome calderone.")
    draft = orchestrator.ingest("mi apri chrome?")

    assert draft.intent == ConversationIntent.OPEN_APPLICATION.value
    assert draft.question == ""
    assert draft.task_request is not None
    assert "calderone" not in draft.summary.casefold()
    assert draft.task_request.metadata["intent"] == ConversationIntent.OPEN_APPLICATION.value


def test_conversation_orchestrator_general_chat_is_cordial_and_taskless(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)

    draft = orchestrator.ingest("ciao, cosa sai fare?")

    assert draft.intent == ConversationIntent.GENERAL_CHAT.value
    assert draft.task_request is None
    assert draft.question == ""
    assert draft.summary.startswith("Certo")


def test_conversation_orchestrator_keeps_active_folder_after_result_and_follow_up(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    folder = tmp_path / "Desktop" / "calderone"
    folder.mkdir(parents=True)
    first = orchestrator.ingest("Controlla cosa c'è nella cartella sul Desktop di nome calderone.")
    assert first.task_request is not None
    orchestrator.record_result(
        {
            "session_id": "session-1",
            "result": {
                "summary": "Elenco pronto",
                "output": {
                    "requested_action": "LIST_DIRECTORY",
                    "items": [
                        {"path": str(folder / "uno.txt"), "name": "uno.txt", "kind": "file"},
                        {"path": str(folder / "due.txt"), "name": "due.txt", "kind": "file"},
                    ],
                },
            },
        },
        task_request=first.task_request,
    )

    state = orchestrator.state()
    assert state.active_resource_path == str(folder.resolve())
    assert state.last_result == "Elenco pronto"
    assert state.active_listing and state.active_listing[0]["name"] == "uno.txt"
    assert "LIST_DIRECTORY" in state.performed_operations

    follow_up = orchestrator.ingest("Descrivimi i file.")

    assert follow_up.question == ""
    assert follow_up.intent == ConversationIntent.INSPECT_FOLDER.value
    assert follow_up.acquired_information["active_resource_path"] == str(folder.resolve())
    assert follow_up.acquired_information["active_task"] == "describe_files"
    assert any(str(folder.resolve()) == path for path in follow_up.folders)


def test_conversation_orchestrator_asks_for_choice_when_multiple_matches(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "SURF").mkdir(parents=True)
    (tmp_path / "Desktop" / "SURF copia").mkdir(parents=True)

    draft = orchestrator.preview("Controlla la cartella SURF sul Desktop.")

    assert draft.state == ConversationStatus.ASK_IF_NEEDED
    assert "corrispondenze" in draft.question.lower()
    assert draft.missing_information


def test_conversation_orchestrator_requests_confirmation_for_sensitive_path(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))

    draft = orchestrator.preview(f"Controlla la cartella {system_root}")

    assert draft.confirmation_required is True
    assert "conferma" in draft.question.lower()


def test_conversation_orchestrator_declares_unsupported_format_limit(
    tmp_path: Path,
) -> None:
    orchestrator = _orchestrator(tmp_path)
    (tmp_path / "Desktop" / "report.docx").write_bytes(b"fake-docx")

    draft = orchestrator.preview("Controlla il file report.docx sul Desktop")

    assert draft.intent == ConversationIntent.INSPECT_FILES.value
    assert any("formato non supportato" in item for item in draft.missing_information)
    assert "formato" in draft.question.lower()
