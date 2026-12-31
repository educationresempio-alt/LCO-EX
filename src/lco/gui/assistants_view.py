"""Chat-first LCO AI assistants experience."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import threading
import tkinter as tk
from dataclasses import asdict, dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from lco.agents import (
    AgentBuildError,
    AgentBuilder,
    AgentManifest,
    AgentStatus,
    AssistantIdentity,
    AssistantRuntime,
    MemoryKind,
)
from lco.ai import ConversationDraft, ConversationOrchestrator, ConversationTaskRequest
from lco.ai.provider import OllamaProvider, OllamaProviderConfig, ProviderUnavailableError
from lco.project import ExternalProject, ExternalProjectProbe

from .controller import GuiController
from .developer_agent_view import DeveloperAgentView
from .view_models import AssistantDefinition, WorkMode


_PATH_RE = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^<>\n\r\"|?*]+")
_DOMAIN_RE = re.compile(r"\b(?:https?://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?\b", re.I)
IMMEDIATE_ACTION_INTENTS = {"open_application", "web_search"}


@dataclass(frozen=True)
class _DraftHint:
    intent: str
    name: str
    purpose: str
    summary: str
    task_request: ConversationTaskRequest | None
    folders: tuple[str, ...]
    domains: tuple[str, ...]
    mode: str
    max_steps: int
    actions: tuple[str, ...]
    confirmations: tuple[str, ...]
    stop_condition: str
    question: str = ""


class AssistantsView(ttk.Frame):
    """Chat-first assistant hub with hidden technical details."""

    def __init__(self, master: tk.Misc, controller: GuiController | None = None, store: Path | None = None) -> None:
        super().__init__(master, padding=18)
        self.controller = controller
        self.store = store or Path(".lco-state/assistants")
        self.store.mkdir(parents=True, exist_ok=True)

        self.name = tk.StringVar()
        self.purpose = tk.StringVar()
        self.folders = tk.StringVar()
        self.domains = tk.StringVar()
        self.mode = tk.StringVar(value="Solo locale")
        self.steps = tk.IntVar(value=8)
        self.actions = tk.StringVar(value="show_status, run_diagnostics")
        self.confirmation = tk.StringVar(value="filesystem, upload, install")
        self.stop_condition = tk.StringVar(value="obiettivo raggiunto, consenso negato o limite")
        self.agent_status = tk.StringVar(value="LCO AI pronta")
        self.external_status = tk.StringVar(value="Non verificato")
        self.assistant_memory_status = tk.StringVar(value="Memoria: seleziona un assistente")
        self.assistant_skill_status = tk.StringVar(value="Skill: nessuna selezione")
        self.assistant_learning_status = tk.StringVar(value="Apprendimento: nessuna selezione")

        self.current_manifest: AgentManifest | None = None
        self.current_draft: ConversationDraft | None = None
        self.current_task_request: ConversationTaskRequest | None = None
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._closed = False
        self._running = False
        self._cancel_requested = False
        self._attachments: list[str] = []
        self._summary_visible = False
        self._details_visible = False
        # Inference is off the Tk thread; allow the remote local model a bounded turn.
        self._conversation_timeout_ms = int(os.environ.get("LCO_AI_CHAT_TIMEOUT_MS", "65000"))
        self._conversation_request_id = 0
        self._conversation_timeout_job: str | None = None
        self._last_user_message = ""

        try:
            provider = OllamaProvider(OllamaProviderConfig.from_env())
        except (ProviderUnavailableError, ValueError):
            provider = None
        self.agent_builder = AgentBuilder(self.store, Path.cwd(), provider)
        shared_conversation = (
            getattr(self.controller, "conversation", None)
            if self.controller is not None
            else None
        )
        self.conversation = shared_conversation or ConversationOrchestrator(
            Path.cwd(),
            state_dir=self.store / "conversations",
            provider=provider,
        )

        self._build()
        self._refresh_assistants()
        self.after(60, self._poll)

    def _build(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.notebook = ttk.Notebook(self)
        self.notebook.grid(row=0, column=0, sticky="nsew")

        self.chat_tab = ttk.Frame(self.notebook, padding=14)
        self.assistants_tab = ttk.Frame(self.notebook, padding=14)
        self.developer_tab = ttk.Frame(self.notebook, padding=8)
        self.projects_tab = ttk.Frame(self.notebook, padding=14)

        self.notebook.add(self.chat_tab, text="LCO AI")
        self.notebook.add(self.assistants_tab, text="I miei assistenti")
        self.notebook.add(self.developer_tab, text="Agente sviluppatore")
        self.notebook.add(self.projects_tab, text="Progetti controllati")
        self.notebook.select(self.chat_tab)

        self._build_chat_tab()
        self._build_assistants_tab()
        self._build_developer_tab()
        self._build_projects_tab()

    def _build_chat_tab(self) -> None:
        self.chat_tab.columnconfigure(0, weight=3)
        self.chat_tab.columnconfigure(1, weight=1)
        self.chat_tab.rowconfigure(1, weight=1)

        ttk.Label(self.chat_tab, text="LCO AI", font=("Segoe UI", 20, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(
            self.chat_tab,
            text="Descrivi cosa vuoi fare. LCO AI preparerà il lavoro e te lo farà approvare prima di avviarlo.",
            wraplength=860,
        ).grid(row=0, column=1, sticky="e")

        left = ttk.Frame(self.chat_tab)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(0, weight=1)

        history_frame = ttk.LabelFrame(left, text="Chat LCO AI", padding=8)
        history_frame.grid(row=0, column=0, sticky="nsew")
        history_frame.rowconfigure(0, weight=1)
        history_frame.columnconfigure(0, weight=1)

        self.chat_history = tk.Text(history_frame, height=18, wrap="word", state="disabled")
        self.chat_history.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(history_frame, orient="vertical", command=self.chat_history.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.chat_history.configure(yscrollcommand=scrollbar.set)

        input_frame = ttk.LabelFrame(left, text="Scrivi qui", padding=8)
        input_frame.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        input_frame.columnconfigure(0, weight=1)

        self.chat_input = tk.Text(input_frame, height=4, wrap="word")
        self.chat_input.grid(row=0, column=0, columnspan=4, sticky="ew")
        self.chat_input.bind("<Control-Return>", self._submit_chat_event)

        ttk.Button(input_frame, text="Invia", command=self._submit_chat).grid(
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Button(
            input_frame, text="Allega file o cartella", command=self._attach_path
        ).grid(row=1, column=1, sticky="w", padx=6, pady=(8, 0))
        self.stop_button = ttk.Button(input_frame, text="Stop", command=self.stop)
        self.stop_button.grid(row=1, column=2, sticky="w", padx=6, pady=(8, 0))
        self.stop_button.grid_remove()
        ttk.Button(
            input_frame,
            text="Dettagli tecnici e sicurezza",
            command=self.toggle_technical_details,
        ).grid(row=1, column=3, sticky="e", pady=(8, 0))

        ttk.Label(left, textvariable=self.agent_status, wraplength=860).grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )

        attachments_frame = ttk.LabelFrame(left, text="Allegati", padding=6)
        attachments_frame.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        self.attachments_list = tk.Listbox(attachments_frame, height=3)
        self.attachments_list.pack(fill="both", expand=True)

        self.summary_frame = ttk.LabelFrame(left, text="Ho preparato il lavoro", padding=8)
        self.summary_text = tk.Text(self.summary_frame, height=10, wrap="word", state="disabled")
        self.summary_text.pack(fill="both", expand=True)
        summary_buttons = ttk.Frame(self.summary_frame)
        summary_buttons.pack(fill="x", pady=(8, 0))
        self.summary_primary_button = ttk.Button(summary_buttons, text="Avvia controllo", command=self.create_and_start)
        self.summary_primary_button.pack(side="left")
        self.summary_secondary_button = ttk.Button(summary_buttons, text="Modifica richiesta", command=self.edit_agent)
        self.summary_secondary_button.pack(side="left", padx=6)
        self.summary_details_button = ttk.Button(summary_buttons, text="Mostra dettagli tecnici", command=self.toggle_technical_details)
        self.summary_details_button.pack(side="left", padx=6)
        self.summary_cancel_button = ttk.Button(summary_buttons, text="Annulla", command=self.cancel_draft)
        self.summary_cancel_button.pack(side="left")
        self.summary_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        self.summary_frame.grid_remove()

        self.technical_frame = ttk.LabelFrame(
            left, text="Dettagli tecnici e sicurezza", padding=8
        )
        self.technical_frame.grid(row=5, column=0, sticky="ew", pady=(10, 0))
        self.technical_frame.grid_remove()
        self._build_technical_fields(self.technical_frame)

        right = ttk.Frame(self.chat_tab)
        right.grid(row=1, column=1, sticky="nsew")
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text="I miei assistenti", font=("Segoe UI", 14, "bold")).grid(
            row=0, column=0, sticky="w"
        )
        self.compact_assistants = tk.Listbox(right, height=14)
        self.compact_assistants.grid(row=1, column=0, sticky="nsew", pady=(6, 6))
        compact_buttons = ttk.Frame(right)
        compact_buttons.grid(row=2, column=0, sticky="ew")
        ttk.Button(compact_buttons, text="Aggiorna", command=self._refresh_assistants).pack(
            side="left"
        )
        ttk.Button(
            compact_buttons,
            text="Apri elenco completo",
            command=lambda: self.notebook.select(self.assistants_tab),
        ).pack(side="left", padx=6)

        self.chat_history_insert(
            "LCO AI",
            "Descrivi il tuo obiettivo e LCO AI preparerà il lavoro con conferma prima dell'avvio.",
        )

    def _build_technical_fields(self, parent: ttk.LabelFrame) -> None:
        parent.columnconfigure(1, weight=1)
        fields = (
            ("Nome", self.name),
            ("Descrizione", self.purpose),
            ("Cartelle autorizzate (;)", self.folders),
            ("Domini allowlist (,)", self.domains),
            ("Azioni consentite (,)", self.actions),
            ("Conferma obbligatoria (,)", self.confirmation),
            ("Condizione di arresto", self.stop_condition),
        )
        for row, (label, variable) in enumerate(fields):
            ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(parent, textvariable=variable, width=74).grid(
                row=row, column=1, sticky="ew", padx=8
            )
        ttk.Label(parent, text="Modalità").grid(row=7, column=0, sticky="w")
        ttk.Combobox(
            parent,
            textvariable=self.mode,
            values=("Solo locale", "Browser", "Locale + Codex"),
            state="readonly",
            width=22,
        ).grid(row=7, column=1, sticky="w", padx=8)
        ttk.Label(parent, text="Passaggi massimi").grid(row=8, column=0, sticky="w")
        ttk.Spinbox(parent, from_=1, to=20, textvariable=self.steps, width=8).grid(
            row=8, column=1, sticky="w", padx=8
        )
        ttk.Label(
            parent,
            text="I dettagli tecnici restano facoltativi e si compilano solo quando necessari.",
            wraplength=760,
        ).grid(row=9, column=0, columnspan=2, sticky="w", pady=(8, 0))
        buttons = ttk.Frame(parent)
        buttons.grid(row=10, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for label, command in (
            ("Analizza", self.analyze_agent),
            ("Crea", self.create_agent),
            ("Testa", self.test_agent),
            ("Avvia", self.start_agent),
            ("Elimina", self.delete_agent),
            ("Rollback", self.rollback_agent),
        ):
            ttk.Button(buttons, text=label, command=command).pack(side="left", padx=2)

    def _build_assistants_tab(self) -> None:
        self.assistants_tab.columnconfigure(0, weight=1)
        ttk.Label(
            self.assistants_tab,
            text="Assistenti già creati",
            font=("Segoe UI", 18, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            self.assistants_tab,
            text="Qui trovi gli agenti registrati. Le azioni avanzate restano nel menu 'Altre azioni'.",
            wraplength=800,
        ).grid(row=1, column=0, sticky="w", pady=(2, 8))
        self.assistant_tree = ttk.Treeview(
            self.assistants_tab,
            columns=("agent_id", "status", "version"),
            show="headings",
            height=14,
        )
        self.assistant_tree.heading("agent_id", text="Assistente")
        self.assistant_tree.heading("status", text="Stato")
        self.assistant_tree.heading("version", text="Versione")
        self.assistant_tree.column("agent_id", width=240, anchor="w")
        self.assistant_tree.column("status", width=130, anchor="w")
        self.assistant_tree.column("version", width=120, anchor="w")
        self.assistant_tree.grid(row=2, column=0, sticky="nsew")
        self.assistants_tab.rowconfigure(2, weight=1)
        actions = ttk.Frame(self.assistants_tab)
        actions.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="Aggiorna elenco", command=self._refresh_assistants).pack(
            side="left"
        )
        ttk.Button(actions, text="Apri in LCO AI", command=self.load_selected_assistant).pack(
            side="left", padx=6
        )
        menu = tk.Menu(actions, tearoff=False)
        menu.add_command(label="Duplica", command=self.duplicate_agent)
        menu.add_command(label="Disabilita", command=self.disable_agent)
        menu.add_command(label="Rollback", command=self.rollback_selected_assistant)
        menu.add_command(label="Elimina", command=self.delete_agent)
        menubutton = ttk.Menubutton(actions, text="Altre azioni")
        menubutton["menu"] = menu
        menubutton.pack(side="left", padx=6)
        lifecycle = ttk.LabelFrame(self.assistants_tab, text="Memoria, skill e apprendimento", padding=8)
        lifecycle.grid(row=4, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(lifecycle, textvariable=self.assistant_memory_status).pack(anchor="w")
        ttk.Label(lifecycle, textvariable=self.assistant_skill_status).pack(anchor="w", pady=(3, 0))
        ttk.Label(lifecycle, textvariable=self.assistant_learning_status).pack(anchor="w", pady=(3, 0))
        ttk.Label(
            lifecycle,
            text="Le memorie sono separate per assistente. Solo le skill ACTIVE possono essere riutilizzate automaticamente.",
            wraplength=780,
        ).pack(anchor="w", pady=(6, 0))
        self.assistant_tree.bind("<<TreeviewSelect>>", lambda _event: self._selected_assistant_preview())

    def _build_developer_tab(self) -> None:
        self.developer = DeveloperAgentView(self.developer_tab, Path.cwd())
        self.developer.pack(fill="both", expand=True)

    def _build_projects_tab(self) -> None:
        self.projects_tab.columnconfigure(0, weight=1)
        ttk.Label(
            self.projects_tab,
            text="Progetti controllati",
            font=("Segoe UI", 18, "bold"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            self.projects_tab,
            text="La supervisione di progetti esterni rimane separata dalla chat principale.",
            wraplength=800,
        ).grid(row=1, column=0, sticky="w", pady=(2, 8))
        ttk.Label(self.projects_tab, textvariable=self.external_status, wraplength=800).grid(
            row=2, column=0, sticky="w"
        )
        buttons = ttk.Frame(self.projects_tab)
        buttons.grid(row=3, column=0, sticky="w", pady=(10, 0))
        ttk.Button(buttons, text="Aggiorna stato", command=self.refresh_external).pack(
            side="left"
        )
        ttk.Button(buttons, text="Riprendi controllo", command=self.resume_external).pack(
            side="left", padx=6
        )
        ttk.Button(buttons, text="Apri orchestrazione modelli", command=self.open_orchestration).pack(
            side="left"
        )

    def chat_history_insert(self, speaker: str, message: str) -> None:
        self.chat_history.configure(state="normal")
        self.chat_history.insert("end", f"{speaker}: {message}\n\n")
        self.chat_history.see("end")
        self.chat_history.configure(state="disabled")

    def _append_attachments(self, paths: tuple[str, ...]) -> None:
        for path in paths:
            if path and path not in self._attachments:
                self._attachments.append(path)
        self.attachments_list.delete(0, tk.END)
        for path in self._attachments:
            self.attachments_list.insert(tk.END, path)

    def _attach_path(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Scegli una cartella")
        if folder:
            self._append_attachments((folder,))
            self.agent_status.set(f"Allegato aggiunto: {folder}")
            return
        files = filedialog.askopenfilenames(parent=self, title="Scegli uno o più file")
        if files:
            self._append_attachments(tuple(files))
            self.agent_status.set(f"Allegati aggiunti: {len(files)} file")

    def _submit_chat(self) -> None:
        message = self.chat_input.get("1.0", "end").strip()
        if not message:
            messagebox.showerror("LCO AI", "Scrivi qualcosa da fare", parent=self)
            return
        self.chat_input.delete("1.0", "end")
        self._reset_transient_conversation_state()
        self.chat_history_insert("Tu", message)
        self._last_user_message = message
        if self._running:
            if "stop" in message.casefold() or "annulla" in message.casefold():
                self.stop()
            else:
                self.agent_status.set("LCO AI è già al lavoro; puoi scrivere Stop per fermare la sessione.")
                self.chat_history_insert("LCO AI", "Sto già lavorando. Se vuoi fermarmi, scrivi Stop.")
            return
        self._running = True
        self._cancel_requested = False
        self.stop_button.grid()
        self.stop_button.state(["!disabled"])
        self.agent_status.set("Comprendo richiesta...")
        request_id = self._next_conversation_request_id()
        self._clear_conversation_timeout()
        timeout_attachments = tuple(self._attachments)

        def timeout_callback() -> None:
            self._conversation_timeout(request_id, message, timeout_attachments)

        self._conversation_timeout_job = self.after(self._conversation_timeout_ms, timeout_callback)
        threading.Thread(
            target=self._conversation_worker,
            args=(request_id, message, tuple(self._attachments)),
            daemon=True,
        ).start()

    def _submit_chat_event(self, _event: tk.Event[tk.Misc]) -> str:
        self._submit_chat()
        return "break"

    def _conversation_worker(self, request_id: int, message: str, attachments: tuple[str, ...]) -> None:
        if self._cancel_requested:
            self._queue.put(("status", (request_id, "Analisi annullata")))
            return
        try:
            draft = self.conversation.ingest(message, attachments=attachments)
            self._queue.put(("conversation", (request_id, draft)))
        except Exception as exc:  # pragma: no cover - surfaced in GUI/tests
            self._queue.put(("error", (request_id, f"Analisi non disponibile: {exc}")))

    def _conversation_timeout(self, request_id: int, message: str, attachments: tuple[str, ...]) -> None:
        del message, attachments
        if self._closed or not self._running or request_id != self._conversation_request_id:
            return
        self._conversation_timeout_job = None
        self.agent_status.set("Sto ancora pensando…")

    def _clear_conversation_timeout(self) -> None:
        if self._conversation_timeout_job is None:
            return
        try:
            self.after_cancel(self._conversation_timeout_job)
        except Exception:
            pass
        finally:
            self._conversation_timeout_job = None

    def _next_conversation_request_id(self) -> int:
        self._conversation_request_id += 1
        return self._conversation_request_id

    def _reset_transient_conversation_state(self) -> None:
        self.current_draft = None
        self.current_task_request = None
        self.current_manifest = None
        self._clear_conversation_timeout()
        self.summary_frame.grid_remove()
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.configure(state="disabled")
        self.summary_primary_button.configure(command=self.create_and_start)
        self.summary_secondary_button.configure(command=self.edit_agent)
        self.summary_details_button.configure(command=self.toggle_technical_details)
        self.summary_cancel_button.configure(command=self.cancel_draft)

    def _conversation_status_label(self, draft: ConversationDraft) -> str:
        if draft.intent in {"chat", "clarify"}:
            return "Pronto per rispondere"
        if draft.intent in IMMEDIATE_ACTION_INTENTS:
            return "Pronto per avviare"
        if draft.question:
            if draft.intent == "inspect_folder" or "cartella" in draft.question.casefold() or "corrispondenze" in draft.question.casefold():
                return "Serve una scelta"
            return "Serve una scelta"
        if draft.intent == "inspect_folder" and draft.task_request is not None:
            return "Cartella trovata"
        if draft.task_request is not None:
            return "Pronto per avviare"
        if "cartella" in draft.summary.casefold():
            return "Cerco cartella"
        return "Comprendo richiesta"

    def _configure_summary_actions(self, draft: ConversationDraft) -> None:
        is_folder_flow = draft.intent == "inspect_folder"
        is_browser_flow = draft.intent in IMMEDIATE_ACTION_INTENTS
        if draft.question:
            self.summary_primary_button.configure(text="Cerca automaticamente", command=self._auto_search_current_request)
            self.summary_secondary_button.configure(text="Seleziona cartella", command=self._select_folder_for_current_request)
        elif is_browser_flow:
            self.summary_primary_button.configure(text="Avvia browser", command=self.create_and_start)
            self.summary_secondary_button.configure(text="Modifica richiesta", command=self.edit_agent)
        elif is_folder_flow and draft.task_request is not None:
            self.summary_primary_button.configure(text="Avvia controllo", command=self.create_and_start)
            self.summary_secondary_button.configure(text="Seleziona un'altra cartella", command=self._select_folder_for_current_request)
        else:
            self.summary_primary_button.configure(text="Avvia controllo", command=self.create_and_start)
            self.summary_secondary_button.configure(text="Modifica richiesta", command=self.edit_agent)
        self.summary_details_button.configure(text="Mostra dettagli tecnici", command=self.toggle_technical_details)
        self.summary_cancel_button.configure(text="Annulla", command=self.cancel_draft)

    def _auto_search_current_request(self) -> None:
        if self._last_user_message:
            draft = self.conversation.preview(self._last_user_message, attachments=tuple(self._attachments))
            self._show_conversation_summary(draft)
            self.agent_status.set(self._conversation_status_label(draft))

    def _select_folder_for_current_request(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Seleziona cartella")
        if not folder:
            return
        self._append_attachments((folder,))
        self.agent_status.set(f"Cartella selezionata: {folder}")
        if self._last_user_message:
            draft = self.conversation.preview(self._last_user_message, attachments=tuple(self._attachments))
            self._show_conversation_summary(draft)
            self.agent_status.set(self._conversation_status_label(draft))

    def _draft_from_message(self, message: str) -> _DraftHint:
        draft = self.conversation.preview(message, attachments=tuple(self._attachments))
        mode = {
            "browser_task": "browser",
            "web_search": "browser",
            "open_application": "browser",
            "create_agent": "api",
            "coding_task": "api",
            "developer_task": "api",
        }.get(draft.intent, "local")
        return _DraftHint(
            intent=draft.intent,
            name=draft.name,
            purpose=draft.purpose,
            summary=draft.summary,
            task_request=draft.task_request,
            folders=draft.folders,
            domains=draft.domains,
            mode=mode,
            max_steps=draft.max_steps,
            actions=draft.actions,
            confirmations=draft.confirmations,
            stop_condition=draft.stop_condition,
            question=draft.question,
        )

    def _missing_question(
        self, lower: str, folders: tuple[str, ...], domains: tuple[str, ...], mode: str
    ) -> str:
        folder_hints = ("cartella", "directory", "folder", "surf", "documenti", "file")
        browser_hints = ("browser", "sito", "web", "pagina", "url", "link")
        document_hints = ("documento", "documenti", "progetto", "registro", "surv", "surf")
        if any(hint in lower for hint in browser_hints) and mode == "browser" and not domains:
            return "Quale sito o dominio devo usare?"
        if any(hint in lower for hint in folder_hints) and not folders:
            return "Posso cercare automaticamente la cartella richiesta oppure puoi selezionarla."
        if any(hint in lower for hint in document_hints) and not folders:
            return "Dove trovo la cartella o i documenti di riferimento?"
        return ""

    def _pick_mode(self, lower: str, domains: tuple[str, ...]) -> str:
        if domains or any(hint in lower for hint in ("browser", "web", "sito", "pagina", "url", "link", "chrome", "internet")):
            return "browser"
        if any(hint in lower for hint in ("api", "endpoint", "integrazione", "servizio remoto")):
            return "api"
        return "local"

    def _pick_actions(
        self,
        lower: str,
        mode: str,
        folders: tuple[str, ...],
        domains: tuple[str, ...],
    ) -> tuple[str, ...]:
        actions: list[str] = ["show_status", "run_diagnostics"]
        if any(hint in lower for hint in ("esporta", "report", "riepilogo", "salva")):
            actions.append("export_report")
        if any(hint in lower for hint in ("cartella", "directory", "file", "documento", "documenti", "crea")):
            actions.append("create_folder")
        if folders:
            actions.append("open_data_folder")
        if mode == "browser" and domains:
            actions.append("open_public_url")
        return tuple(dict.fromkeys(actions))

    @staticmethod
    def _extract_paths(text: str) -> tuple[str, ...]:
        paths = []
        for raw in _PATH_RE.findall(text):
            cleaned = raw.rstrip(".,;)")
            if cleaned and cleaned not in paths:
                paths.append(cleaned)
        return tuple(paths)

    @staticmethod
    def _extract_domains(text: str) -> tuple[str, ...]:
        domains: list[str] = []
        for match in _DOMAIN_RE.findall(text):
            if isinstance(match, tuple):
                candidate = match[0] or match[1]
            else:
                candidate = match
            candidate = candidate.strip().rstrip(".,;)")
            if candidate and candidate not in domains:
                domains.append(candidate)
        return tuple(domains)

    def _analyze_worker(self, draft: _DraftHint) -> None:
        if self._cancel_requested:
            self._queue.put(("status", "Analisi annullata"))
            return
        try:
            analysis = self.agent_builder.analyze(
                draft.name,
                draft.purpose,
                mode=draft.mode,
                folders=draft.folders,
                domains=draft.domains,
                max_steps=draft.max_steps,
                confirmations=draft.confirmations,
                stop_condition=draft.stop_condition,
                actions=draft.actions,
            )
            self._queue.put(("analysis", analysis))
        except Exception as exc:  # pragma: no cover - surfaced in GUI/tests
            self._queue.put(("error", f"Analisi non disponibile: {exc}"))

    def _show_summary(self, manifest: AgentManifest) -> None:
        self.current_manifest = manifest
        summary = "\n".join(
            (
                f"Nome: {manifest.name}",
                f"Cosa controllerà: {manifest.objective}",
                f"Cartelle utilizzate: {', '.join(manifest.filesystem_paths) or 'nessuna'}",
                f"Domini di riferimento: {', '.join(manifest.allowed_domains) or 'nessuno'}",
                f"Operazioni previste: {', '.join(manifest.capabilities) or 'nessuna'}",
                f"Conferme richieste: {', '.join(manifest.confirmations) or 'nessuna'}",
                f"Risultato previsto: {manifest.success_condition}",
            )
        )
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert("1.0", summary)
        self.summary_text.configure(state="disabled")
        self.summary_frame.grid()
        self._summary_visible = True
        self._sync_technical_fields(manifest)
        self.agent_status.set("Ho preparato il lavoro. Puoi creare, modificare o avviare.")
        self.chat_history_insert("LCO AI", "Ho preparato il lavoro. Controlla il riepilogo e conferma quando vuoi avviare.")

    def _show_conversation_summary(self, draft: ConversationDraft) -> None:
        self.current_draft = draft
        self.current_task_request = draft.task_request
        self.current_manifest = None
        response = self._friendly_response(draft)
        question = self._clean_optional_text(draft.question)
        if draft.task_request is None:
            self.current_task_request = None
            self.summary_frame.grid_remove()
            self._summary_visible = False
            visible = response
            if question and question.casefold() not in response.casefold():
                visible = f"{response}\n\n{question}"
            self.chat_history_insert("LCO AI", visible)
            self.agent_status.set(
                "Serve una risposta" if question else "Pronto per rispondere"
            )
            return
        summary_lines = [response]
        if question:
            summary_lines.extend(("", f"Domanda: {question}"))
        if self._details_visible:
            summary_lines.append("")
            summary_lines.append("Dettagli tecnici")
            summary_lines.append(draft.technical_summary)
        self.summary_text.configure(state="normal")
        self.summary_text.delete("1.0", "end")
        self.summary_text.insert("1.0", "\n".join(summary_lines))
        self.summary_text.configure(state="disabled")
        self.summary_frame.grid()
        self._summary_visible = True
        self._sync_draft_fields(draft)
        self._configure_summary_actions(draft)
        self.agent_status.set(self._conversation_status_label(draft))
        self.chat_history_insert("LCO AI", response)
        if draft.task_request is not None and draft.intent in IMMEDIATE_ACTION_INTENTS and not question:
            self.after_idle(self.create_and_start)

    @staticmethod
    def _friendly_response(draft: ConversationDraft) -> str:
        text = str(getattr(draft, "plain_response", "") or getattr(draft, "summary", "") or "").strip()
        if not text:
            return "Ho compreso la richiesta."
        cleaned = text
        for old in (
            "No immediate action taken.",
            "No immediate action taken",
            "None",
            "planner",
            "verifier",
            "domain:",
            "internal summary",
            "technical_summary",
        ):
            cleaned = cleaned.replace(old, "")
        cleaned = cleaned.replace("LCO AI is", "LCO AI è")
        cleaned = re.sub(r"\s{2,}", " ", cleaned)
        cleaned = cleaned.replace(" .", ".").replace(" ,", ",").strip()
        return cleaned or "Ho compreso la richiesta."

    @staticmethod
    def _clean_optional_text(value: object) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        if text.casefold() in {"none", "null", "n/a", "na", "nessuna", "nessuno"}:
            return ""
        return text

    def _sync_draft_fields(self, draft: ConversationDraft) -> None:
        self.name.set(draft.name)
        self.purpose.set(draft.purpose)
        self.folders.set("; ".join(draft.folders))
        self.domains.set(", ".join(draft.domains))
        self.mode.set({"local": "Solo locale", "browser": "Browser", "api": "Locale + Codex"}.get(draft.mode, "Solo locale"))
        self.steps.set(max(1, draft.max_steps))
        self.actions.set(", ".join(draft.actions) if draft.actions else "show_status")
        self.confirmation.set(", ".join(draft.confirmations) if draft.confirmations else "filesystem, upload, install")
        self.stop_condition.set(draft.stop_condition)

    def _sync_technical_fields(self, manifest: AgentManifest) -> None:
        self.name.set(manifest.name)
        self.purpose.set(manifest.objective)
        self.folders.set("; ".join(manifest.filesystem_paths))
        self.domains.set(", ".join(manifest.allowed_domains))
        self.mode.set({"local": "Solo locale", "browser": "Browser", "api": "Locale + Codex"}.get(manifest.mode, "Solo locale"))
        self.steps.set(max(1, len(manifest.steps)))
        self.actions.set(", ".join(manifest.capabilities))
        self.confirmation.set(", ".join(manifest.confirmations))
        self.stop_condition.set(manifest.stop_condition)

    def toggle_technical_details(self) -> None:
        self._details_visible = not self._details_visible
        if self._details_visible:
            self.technical_frame.grid()
            self.agent_status.set("Dettagli tecnici e sicurezza aperti")
        else:
            self.technical_frame.grid_remove()
            self.agent_status.set("Dettagli tecnici e sicurezza chiusi")

    def analyze_agent(self) -> None:
        try:
            analysis = self.agent_builder.analyze(
                self.name.get().strip(),
                self.purpose.get().strip(),
                mode=self._mode(),
                folders=tuple(x.strip() for x in self.folders.get().split(";") if x.strip()),
                domains=tuple(x.strip() for x in self.domains.get().split(",") if x.strip()),
                max_steps=max(1, self.steps.get()),
                confirmations=tuple(x.strip() for x in self.confirmation.get().split(",") if x.strip()),
                stop_condition=self.stop_condition.get().strip(),
                actions=tuple(x.strip() for x in self.actions.get().split(",") if x.strip()),
            )
            if analysis.valid and analysis.manifest is not None:
                self._show_summary(analysis.manifest)
                self._refresh_assistants()
            else:
                self.agent_status.set(
                    f"Analisi LCO AI: BLOCCATA - {analysis.reason}; rischi={', '.join(analysis.risks) or 'nessuno'}"
                )
                if analysis.reason:
                    self.chat_history_insert("LCO AI", analysis.reason)
        except (AgentBuildError, ValueError) as exc:
            self.agent_status.set(f"Analisi non disponibile: {exc}")

    def create_agent(self) -> None:
        if self.current_manifest is None:
            self.analyze_agent()
        if self.current_manifest is None:
            return
        if not messagebox.askyesno(
            "Conferma agente",
            "Creare e registrare l'agente con questi permessi?",
            parent=self,
        ):
            self.agent_status.set("Creazione rifiutata o piano non valido")
            return
        try:
            self.agent_builder.approve(self.current_manifest)
            path = self.agent_builder.build(self.current_manifest)
            self.agent_status.set(f"Agente registrato: {path}")
            self.chat_history_insert("LCO AI", f"Agente registrato in {path}")
            self._refresh_assistants()
        except AgentBuildError as exc:
            self.agent_status.set(f"Creazione bloccata: {exc}")

    def create_and_start(self) -> None:
        if self.current_draft is not None and self.current_draft.question:
            self.agent_status.set(self.current_draft.question)
            return
        if self.current_task_request is not None and self.controller is None:
            self.agent_status.set("Controllore GUI non disponibile")
            return
        if self.current_task_request is not None and self.controller is not None:
            if self.current_task_request.requires_confirmation and not messagebox.askyesno(
                "Conferma LCO AI",
                "Confermi l'avvio del lavoro preparato da LCO AI?",
                parent=self,
            ):
                self.agent_status.set("Avvio annullato")
                return
            self._start_task_worker(self.current_task_request)
            return
        if self.current_manifest is None:
            self.analyze_agent()
        if self.current_manifest is None:
            return
        if not messagebox.askyesno(
            "Crea e avvia",
            "Confermi la creazione e l'avvio dell'assistente?",
            parent=self,
        ):
            self.agent_status.set("Avvio annullato")
            return
        self._start_run_worker(self.current_manifest)

    def _start_run_worker(self, manifest: AgentManifest) -> None:
        self._running = True
        self._cancel_requested = False
        self.stop_button.grid()
        self.stop_button.state(["!disabled"])
        self.agent_status.set("LCO AI sta creando e avviando l'assistente...")
        threading.Thread(target=self._run_worker, args=(manifest,), daemon=True).start()

    def _run_worker(self, manifest: AgentManifest) -> None:
        try:
            if self._cancel_requested:
                self._queue.put(("status", "Avvio annullato"))
                return
            approved = self.agent_builder.approve(manifest)
            self.agent_builder.build(approved)
            tested = self.agent_builder.test(approved.agent_id)
            enabled = self.agent_builder.set_status(tested.agent_id, AgentStatus.ENABLED)
            result = self.agent_builder.run(enabled.agent_id, consent=True)
            self._queue.put(("run", (enabled, result)))
        except Exception as exc:  # pragma: no cover - surfaced in GUI/tests
            self._queue.put(("error", f"Avvio bloccato: {exc}"))

    def _start_task_worker(self, task: ConversationTaskRequest) -> None:
        self._running = True
        self._cancel_requested = False
        self.stop_button.grid()
        self.stop_button.state(["!disabled"])
        self.agent_status.set("LCO AI sta eseguendo il lavoro richiesto...")
        threading.Thread(target=self._run_task_worker, args=(task,), daemon=True).start()

    def _run_task_worker(self, task: ConversationTaskRequest) -> None:
        if self.controller is None:
            self._queue.put(("error", "Controllore GUI non disponibile"))
            return
        try:
            if self._cancel_requested:
                self._queue.put(("status", "Avvio annullato"))
                return
            result = self.controller.run(
                task.title,
                handler=task.handler,
                mode=str(task.metadata.get("execution_mode", "local_only")),
                capability_confirmation=task.requires_confirmation,
                metadata=dict(task.metadata),
            )
            self._queue.put(("task", result))
        except Exception as exc:  # pragma: no cover - surfaced in GUI/tests
            self._queue.put(("error", f"Esecuzione bloccata: {exc}"))

    def test_agent(self) -> None:
        if not self._selected_agent_id() and self.current_manifest is None:
            self.agent_status.set("Analizza o seleziona un assistente prima del test")
            return
        try:
            agent_id = self._selected_agent_id() or (self.current_manifest.agent_id if self.current_manifest else "")
            self.current_manifest = self.agent_builder.test(agent_id)
            self._sync_technical_fields(self.current_manifest)
            self.agent_status.set(
                f"Test PASS: {self.current_manifest.agent_id} - {len(self.current_manifest.steps)} step verificati"
            )
            self._refresh_assistants()
        except AgentBuildError as exc:
            self.agent_status.set(f"Test FAIL: {exc}")

    def start_agent(self) -> None:
        if self.current_draft is not None and self.current_draft.question:
            self.agent_status.set(self.current_draft.question)
            return
        if self.current_task_request is not None:
            self.create_and_start()
            return
        if self.current_manifest is None and not self._selected_agent_id():
            self.agent_status.set("Analizza o seleziona prima un assistente")
            return
        manifest = self.current_manifest
        if manifest is None:
            try:
                manifest = self.agent_builder.catalog.load(self._selected_agent_id() or "")
            except AgentBuildError as exc:
                self.agent_status.set(f"Avvio bloccato: {exc}")
                return
        self._start_run_worker(manifest)

    def edit_agent(self) -> None:
        self._details_visible = True
        self.technical_frame.grid()
        self.agent_status.set("Aggiorna i dettagli tecnici, poi riesegui Analizza")

    def edit_current(self) -> None:
        self.edit_agent()

    def duplicate_agent(self) -> None:
        agent_id = self._selected_agent_id()
        if not agent_id and self.current_manifest is None:
            self.agent_status.set("Seleziona un assistente prima della duplicazione")
            return
        if self.current_manifest is not None:
            self.name.set(f"{self.current_manifest.name} copia")
            self.purpose.set(self.current_manifest.objective)
            self.folders.set("; ".join(self.current_manifest.filesystem_paths))
            self.domains.set(", ".join(self.current_manifest.allowed_domains))
            self.mode.set({"local": "Solo locale", "browser": "Browser", "api": "Locale + Codex"}.get(self.current_manifest.mode, "Solo locale"))
            self.steps.set(max(1, len(self.current_manifest.steps)))
            self.actions.set(", ".join(self.current_manifest.capabilities))
            self.confirmation.set(", ".join(self.current_manifest.confirmations))
            self.stop_condition.set(self.current_manifest.stop_condition)
            self.current_manifest = None
            self.agent_status.set("Duplica pronto: modifica il nome e analizza")
            return
        try:
            manifest = self.agent_builder.catalog.load(agent_id)
            self.current_manifest = manifest
            self.name.set(f"{manifest.name} copia")
            self.purpose.set(manifest.objective)
            self.folders.set("; ".join(manifest.filesystem_paths))
            self.domains.set(", ".join(manifest.allowed_domains))
            self.mode.set({"local": "Solo locale", "browser": "Browser", "api": "Locale + Codex"}.get(manifest.mode, "Solo locale"))
            self.steps.set(max(1, len(manifest.steps)))
            self.actions.set(", ".join(manifest.capabilities))
            self.confirmation.set(", ".join(manifest.confirmations))
            self.stop_condition.set(manifest.stop_condition)
            self.agent_status.set("Duplica pronto: modifica il nome e analizza")
        except AgentBuildError as exc:
            self.agent_status.set(f"Duplica non disponibile: {exc}")

    def disable_agent(self) -> None:
        agent_id = self._selected_agent_id()
        if not agent_id and self.current_manifest is None:
            self.agent_status.set("Seleziona un assistente prima della disabilitazione")
            return
        try:
            if self.current_manifest is not None:
                self.current_manifest = self.agent_builder.set_status(self.current_manifest.agent_id, AgentStatus.DISABLED)
                self.agent_status.set("Agente DISABLED; nessuna esecuzione")
            else:
                self.agent_builder.set_status(agent_id, AgentStatus.DISABLED)
                self.agent_status.set("Agente DISABLED; nessuna esecuzione")
            self._refresh_assistants()
        except AgentBuildError as exc:
            self.agent_status.set(f"Disabilitazione bloccata: {exc}")

    def delete_agent(self) -> None:
        agent_id = self._selected_agent_id() or (self.current_manifest.agent_id if self.current_manifest else "")
        if not agent_id:
            self.agent_status.set("Seleziona un assistente prima dell'eliminazione")
            return
        if not messagebox.askyesno("Elimina assistente", "Eliminare solo i file dell'assistente?", parent=self):
            return
        try:
            shutil.rmtree(self.store / agent_id, ignore_errors=False)
            self.current_manifest = None
            self.agent_status.set("Assistente eliminato")
            self._refresh_assistants()
        except OSError as exc:
            self.agent_status.set(f"Eliminazione non disponibile: {exc}")

    def rollback_agent(self) -> None:
        agent_id = self._selected_agent_id() or (self.current_manifest.agent_id if self.current_manifest else "")
        if not agent_id:
            self.agent_status.set("Seleziona un assistente prima del rollback")
            return
        if not messagebox.askyesno("Rollback assistente", "Ripristinare la versione precedente?", parent=self):
            self.agent_status.set("Rollback annullato")
            return
        try:
            self.current_manifest = self.agent_builder.catalog.rollback(agent_id)
            self._sync_technical_fields(self.current_manifest)
            self.agent_status.set(f"Rollback completato: {self.current_manifest.version} DISABLED")
            self._refresh_assistants()
        except AgentBuildError as exc:
            self.agent_status.set(f"Rollback non disponibile: {exc}")

    def rollback_selected_assistant(self) -> None:
        self.rollback_agent()

    def save(self) -> None:
        if not self.name.get().strip() or not self.purpose.get().strip():
            messagebox.showerror("Assistenti", "Nome e scopo sono obbligatori", parent=self)
            return
        item = AssistantDefinition(
            self.name.get().strip(),
            self.purpose.get().strip(),
            tuple(x.strip() for x in self.folders.get().split(";") if x.strip()),
            WorkMode.LOCAL_ONLY if self.mode.get() == "Solo locale" else WorkMode.ORCHESTRATED,
            max(1, self.steps.get()),
            self.confirmation.get().strip(),
            self.stop_condition.get().strip(),
        )
        target_dir = self.store / "drafts"
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / f"{self._slug(item.name)}.json"
        target.write_text(json.dumps(asdict(item), ensure_ascii=False, indent=2), encoding="utf-8")
        messagebox.showinfo("Assistenti", f"Assistente salvato:\n{target}", parent=self)
        self.agent_status.set(f"Assistente salvato: {target.name}")

    def cancel_draft(self) -> None:
        self.current_manifest = None
        self.current_draft = None
        self.current_task_request = None
        self.name.set("")
        self.purpose.set("")
        self.folders.set("")
        self.domains.set("")
        self.actions.set("show_status, run_diagnostics")
        self.confirmation.set("filesystem, upload, install")
        self.stop_condition.set("obiettivo raggiunto, consenso negato o limite")
        self._attachments.clear()
        self.attachments_list.delete(0, tk.END)
        self.summary_frame.grid_remove()
        self._summary_visible = False
        self.agent_status.set("Bozza annullata")
        self.chat_history_insert("LCO AI", "Bozza annullata.")
        try:
            self.conversation.reset()
        except Exception:
            pass

    def load_selected_assistant(self) -> None:
        agent_id = self._selected_agent_id()
        if not agent_id:
            self.agent_status.set("Seleziona un assistente prima di aprirlo")
            return
        try:
            self.current_manifest = self.agent_builder.catalog.load(agent_id)
            self.current_draft = None
            self.current_task_request = None
            self._sync_technical_fields(self.current_manifest)
            self._show_summary(self.current_manifest)
            self.notebook_select_chat()
        except AgentBuildError as exc:
            self.agent_status.set(f"Assistente non disponibile: {exc}")

    def notebook_select_chat(self) -> None:
        self.notebook.select(self.chat_tab)

    def _selected_agent_id(self) -> str:
        selection = self.assistant_tree.selection()
        if not selection:
            return ""
        return str(self.assistant_tree.item(selection[0], "values")[0])

    def _selected_assistant_preview(self) -> None:
        agent_id = self._selected_agent_id()
        if not agent_id:
            return
        try:
            manifest = self.agent_builder.catalog.load(agent_id)
            runtime = AssistantRuntime.open(
                self.agent_builder.runtime_root,
                AssistantIdentity(manifest.agent_id, manifest.name, manifest.objective, manifest.version),
            )
            memories = runtime.memory.list()
            skills = runtime.skills.list()
            active = sum(skill.status.value == "ACTIVE" for skill in skills)
            self.agent_status.set(
                f"{manifest.name} · {manifest.status.value} · step={len(manifest.steps)}"
            )
            by_kind = {kind.value: len(runtime.memory.list(kind)) for kind in MemoryKind}
            self.assistant_memory_status.set(
                "Memoria: " + ", ".join(f"{name}={count}" for name, count in by_kind.items() if count)
                if memories else "Memoria: nessun elemento persistito"
            )
            self.assistant_skill_status.set(f"Skill: {len(skills)} totali · {active} ACTIVE")
            self.assistant_learning_status.set(
                "Apprendimento: pronto, governato e reversibile" if skills else "Apprendimento: nessuna skill appresa"
            )
        except AgentBuildError:
            pass

    @staticmethod
    def _slug(text: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")
        return slug or "assistente"

    def _refresh_assistants(self) -> None:
        if not hasattr(self, "assistant_tree"):
            return
        for item in self.assistant_tree.get_children():
            self.assistant_tree.delete(item)
        for manifest in self.agent_builder.catalog.list():
            self.assistant_tree.insert(
                "",
                "end",
                values=(manifest.agent_id, manifest.status.value, manifest.version),
            )
        if hasattr(self, "compact_assistants"):
            self.compact_assistants.delete(0, tk.END)
            for manifest in self.agent_builder.catalog.list():
                self.compact_assistants.insert(
                    tk.END,
                    f"{manifest.agent_id} · {manifest.status.value} · {manifest.version}",
                )

    def _mode(self) -> str:
        return {
            "Solo locale": "local",
            "Browser": "browser",
            "Locale + Codex": "api",
        }.get(self.mode.get(), "local")

    def _set_running(self, running: bool) -> None:
        self._running = running
        if running:
            self.stop_button.grid()
            self.stop_button.state(["!disabled"])
        else:
            self.stop_button.grid_remove()
        if not running:
            self._cancel_requested = False

    def _poll(self) -> None:
        if self._closed:
            return
        try:
            kind, value = self._queue.get_nowait()
        except queue.Empty:
            self.after(60, self._poll)
            return
        if kind == "analysis":
            analysis = value
            if isinstance(analysis, tuple) and len(analysis) == 2:
                manifest, reason = analysis
                if isinstance(manifest, AgentManifest):
                    self._show_summary(manifest)
                    if reason:
                        self.agent_status.set(str(reason))
            elif isinstance(analysis, AgentManifest):
                self._show_summary(analysis)
            elif hasattr(analysis, "valid"):
                try:
                    valid = bool(getattr(analysis, "valid"))
                    reason = str(getattr(analysis, "reason", ""))
                    manifest = getattr(analysis, "manifest", None)
                    risks = getattr(analysis, "risks", ())
                    if valid and isinstance(manifest, AgentManifest):
                        self._show_summary(manifest)
                        self.agent_status.set("Analisi LCO AI: PASS")
                    else:
                        self.agent_status.set(
                            f"Analisi LCO AI: BLOCCATA - {reason}; rischi={', '.join(risks) or 'nessuno'}"
                        )
                        if reason:
                            self.chat_history_insert("LCO AI", str(reason))
                except Exception:
                    self.agent_status.set("Analisi completata")
            self._set_running(False)
            self._refresh_assistants()
        elif kind == "conversation":
            request_id, draft = value if isinstance(value, tuple) and len(value) == 2 else (None, value)
            if request_id is not None and request_id != self._conversation_request_id:
                self.after(60, self._poll)
                return
            if isinstance(draft, ConversationDraft):
                self._clear_conversation_timeout()
                self._show_conversation_summary(draft)
                self.agent_status.set(self._conversation_status_label(draft))
                if request_id is not None:
                    self._conversation_request_id = request_id
            self._set_running(False)
        elif kind == "run":
            if isinstance(value, tuple) and len(value) == 2:
                manifest, result = value
                if isinstance(manifest, AgentManifest):
                    self.current_manifest = manifest
                    self._sync_technical_fields(manifest)
                status = getattr(result, "status", "UNKNOWN")
                step_results = getattr(result, "step_results", ())
                self.agent_status.set(f"Agente {status}: {', '.join(step_results) if step_results else 'nessun dettaglio'}")
                self.chat_history_insert("LCO AI", f"Controllo terminato: {status}")
                self._refresh_assistants()
            self._set_running(False)
        elif kind == "task":
            payload = value if isinstance(value, dict) else {}
            result = payload.get("result", {}) if isinstance(payload, dict) else {}
            outcome = payload.get("outcome", {}) if isinstance(payload, dict) else {}
            summary = ""
            status = "UNKNOWN"
            verified = False
            if isinstance(result, dict):
                status = str(result.get("status", "UNKNOWN"))
                summary = str(
                    result.get("result", result.get("summary", "")) or ""
                ).strip()
                verification = result.get("verification", {})
                if isinstance(verification, dict):
                    verified = bool(verification.get("success"))
                output = result.get("output", {})
                if isinstance(output, dict):
                    output_verification = output.get("verification", {})
                    if isinstance(output_verification, dict):
                        verified = verified or bool(
                            output_verification.get("success")
                        )
            if isinstance(outcome, dict):
                verified = verified or str(outcome.get("status", "")) == "COMPLETED"
            completed = status == "COMPLETED" and verified
            self.agent_status.set(
                "Controllo completato e verificato"
                if completed
                else f"Controllo non completato: {status}"
            )
            if summary:
                self.chat_history_insert("LCO AI", summary)
            elif not completed:
                self.chat_history_insert(
                    "LCO AI",
                    "Non dichiaro il lavoro completato: manca un risultato verificato.",
                )
            try:
                self.conversation.record_result(
                    payload,
                    task_request=self.current_task_request,
                )
            except Exception:
                pass
            self.current_task_request = None
            self._refresh_assistants()
            self._set_running(False)
        elif kind == "question":
            question = str(value)
            self.agent_status.set(question)
            self.chat_history_insert("LCO AI", question)
            self._set_running(False)
        elif kind == "status":
            request_id, message = value if isinstance(value, tuple) and len(value) == 2 else (None, value)
            if request_id is None or request_id == self._conversation_request_id:
                self._clear_conversation_timeout()
                self.agent_status.set(str(message))
                self._set_running(False)
        elif kind == "error":
            request_id, message = value if isinstance(value, tuple) and len(value) == 2 else (None, value)
            if request_id is None or request_id == self._conversation_request_id:
                self._clear_conversation_timeout()
                self.agent_status.set(str(message))
                messagebox.showerror("LCO AI", str(message), parent=self)
                self._set_running(False)
        self.after(60, self._poll)

    def refresh_external(self) -> None:
        setting = os.environ.get("LCO_IFEP_ROOT", "").strip()
        root = Path(setting)
        if not root.is_absolute() or not root.is_dir():
            self.external_status.set("IFEP non registrato")
            return
        try:
            report = ExternalProjectProbe(
                ExternalProject("agent-ai-ifep-local", root, "external-windows-application", "1.0.17")
            ).run()
            memory = Path("docs/memory/projects/agent-ai-ifep-local/acceptance.json")
            acceptance = json.loads(memory.read_text(encoding="utf-8")) if memory.exists() else {}
            checks = acceptance.get("checks", {})
            self.external_status.set(
                f"IFEP {report.version} - API {checks.get('api_health_three_attempts', 'NON VERIFICATO')} - locali {checks.get('local_actions', 'NON VERIFICATI')}"
            )
        except (OSError, ValueError) as exc:
            self.external_status.set(f"Stato non disponibile: {type(exc).__name__}")

    def resume_external(self) -> None:
        messagebox.showinfo(
            "Agent AI IFEP",
            "Verifica percorso e hash dell'installer, poi approva l'installazione Windows.",
            parent=self,
        )

    def open_orchestration(self) -> None:
        window = tk.Toplevel(self)
        window.title("LCO - Orchestrazione modelli")
        window.geometry("940x600")
        from .live_orchestration_panel import LiveOrchestrationPanel

        LiveOrchestrationPanel(window).pack(fill="both", expand=True)

    def stop(self) -> None:
        self._cancel_requested = True
        self._clear_conversation_timeout()
        self._set_running(False)
        self.agent_status.set("Stop richiesto")
        self.chat_history_insert("LCO AI", "Stop richiesto dall'utente.")

    def close(self) -> None:
        self._closed = True
