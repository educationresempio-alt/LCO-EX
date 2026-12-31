from __future__ import annotations

import json
import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from lco.ai import ConversationDraft
from lco.application.local_actions import (
    RequestedAction,
    classify_intent,
)
from lco.openclaw.capabilities import OpenClawCapabilityRouter

from .controller import GuiController
from .usability import UsabilityRecorder
from .view_models import WorkMode, WorkPlan


def action_plan_text(objective: str, plan: WorkPlan) -> str:
    """Describe an action plan without deciding or simulating its execution."""
    intent = classify_intent(objective)
    capability = OpenClawCapabilityRouter._classify_impl(objective)
    if capability is not None:
        if capability.intent == "MULTI_ACTION":
            return (
                "Piano locale verificabile\n"
                "1. Ricerca pubblica\n2. Selezione fonte\n3. Lettura testo\n"
                "4. Sintesi\n5. Creazione Markdown\n6. Verifica file\n\n"
                "È richiesta una conferma prima di inviare richieste alla rete pubblica."
            )
        return (
            f"Capability: {capability.intent}\n"
            f"Destinazione: {capability.location.title()}\n"
            f"File: {capability.name or 'non applicabile'}\n"
            "Esecuzione: locale governata da LCO\n"
            "Verifica: obbligatoria; nessun fallback Echo."
        )
    if intent.requested_action is RequestedAction.CREATE_DIRECTORY:
        return (
            "Azione: creare una cartella\n"
            f"Posizione: {intent.location.title()}\n"
            f"Nome: {intent.name}\n"
            "Esecuzione: locale autorizzata\n"
            "Cloud: non utilizzato\n"
            "Verifica: controllo dell'esistenza della directory\n\n"
            "Il modello locale interpreta e controlla. Le azioni autorizzate "
            "vengono eseguite localmente da LCO."
        )
    return (
        f"Modello locale: {plan.local_work}\n"
        f"Codex: {plan.codex_work}\n"
        f"Passaggi massimi: {plan.max_steps}\n"
        f"Tempo stimato: {plan.estimated_minutes} minuti\n"
        "Motivo: il cloud è usato solo se il lavoro locale non è sufficiente."
    )


class NewWorkView(ttk.Frame):
    def __init__(
        self,
        master: tk.Misc,
        controller: GuiController,
        recorder: UsabilityRecorder | None = None,
    ) -> None:
        super().__init__(master, padding=22)
        self.controller = controller
        self.recorder = recorder or UsabilityRecorder(Path(".lco-state/usability"))
        self.mode = WorkMode.LOCAL_ONLY
        self.objective = tk.StringVar()
        self.workspace_path = tk.StringVar()
        self.agent_selection = tk.StringVar(value="AUTO")
        self.model_selection = tk.StringVar(value="AUTO")
        self.authorization_level = tk.StringVar(value="SAFE_AUTO")
        self.office_mode = tk.StringVar(value="VERIFY")
        self.notes = tk.StringVar()
        self.workflow_preview = tk.StringVar(value="")
        self.status = tk.StringVar(value="Pronto")
        self.plan: WorkPlan | None = None
        self.current_draft: ConversationDraft | None = None
        self._analysis_queue: queue.Queue[tuple[str, int, object]] = queue.Queue()
        self._analysis_request_id = 0
        self._analysis_running = False
        self._workflow_run_id: str | None = None
        self._build()
        self.after(75, self._poll_analysis_queue)

    def set_mode(self, mode: WorkMode) -> None:
        self.mode = mode
        self.mode_label.configure(
            text="Lavoro combinato"
            if mode is WorkMode.ORCHESTRATED
            else "Solo modello locale"
        )
        self._show(0)

    def set_objective(self, objective: str) -> None:
        """Pre-fill the canonical New Work intake from Mission Control."""
        value = objective.strip()
        if value:
            self.objective.set(value)
            self.status.set("Obiettivo ricevuto da Mission Control")
            self._show(0)

    def _build(self) -> None:
        self.mode_label = ttk.Label(
            self, text="Solo modello locale", font=("Segoe UI", 18, "bold")
        )
        self.mode_label.pack(anchor="w")
        self.steps = ttk.Notebook(self)
        self.steps.pack(fill="both", expand=True, pady=12)
        self.pages = [ttk.Frame(self.steps, padding=16) for _ in range(5)]
        for page, title in zip(
            self.pages,
            ("1. Richiesta", "2. Piano", "3. Consenso", "4. In corso", "5. Risultato"),
            strict=True,
        ):
            self.steps.add(page, text=title)
        ttk.Label(self.pages[0], text="Descrivi il risultato che vuoi ottenere").pack(
            anchor="w"
        )
        ttk.Entry(
            self.pages[0], textvariable=self.objective, font=("Segoe UI", 11)
        ).pack(fill="x", pady=8)
        ttk.Label(
            self.pages[0],
            text="Esempi: analizzare un progetto, correggere un errore, preparare documentazione.",
        ).pack(anchor="w")
        intake = ttk.LabelFrame(self.pages[0], text="Opzioni del lavoro", padding=8)
        intake.pack(fill="x", pady=(10, 4))
        intake.columnconfigure(1, weight=1)
        for row, (label, variable) in enumerate(
            (
                ("Workspace (opzionale)", self.workspace_path),
                ("Agente", self.agent_selection),
                ("Modello", self.model_selection),
                ("Autorizzazione", self.authorization_level),
                ("Modalità Office", self.office_mode),
                ("Note", self.notes),
            )
        ):
            ttk.Label(intake, text=label).grid(row=row, column=0, sticky="w", pady=2)
            if label in {"Agente", "Modello", "Autorizzazione", "Modalità Office"}:
                values = {
                    "Agente": ("AUTO", "LCO Office Agent", "Developer Agent", "General Automation Agent"),
                    "Modello": ("AUTO",),
                    "Autorizzazione": ("SAFE_AUTO", "CONFIRM_REQUIRED", "REAL_ACTION", "BLOCKED"),
                    "Modalità Office": ("PREPARE", "VERIFY", "REAL"),
                }[label]
                ttk.Combobox(intake, textvariable=variable, values=values, state="readonly").grid(row=row, column=1, sticky="ew", padx=8)
            else:
                ttk.Entry(intake, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=8)
        ttk.Label(intake, textvariable=self.workflow_preview, wraplength=850).grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.analysis_button = ttk.Button(
            self.pages[0], text="Analizza richiesta", command=self._analyse
        )
        self.analysis_button.pack(anchor="w", pady=16)
        self.plan_text = self._text(self.pages[1])
        self.plan_text.pack(fill="both", expand=True)
        actions = ttk.Frame(self.pages[1])
        actions.pack(anchor="w", pady=10)
        ttk.Button(actions, text="Avvia", command=self._continue).pack(side="left")
        ttk.Button(actions, text="Avvia workflow", command=lambda: self._run_workflow(False)).pack(side="left", padx=8)
        ttk.Button(actions, text="Approva workflow", command=lambda: self._run_workflow(True)).pack(side="left")
        ttk.Button(
            actions, text="Usa solo il modello locale", command=self._force_local
        ).pack(side="left", padx=8)
        ttk.Button(actions, text="Modifica piano", command=lambda: self._show(0)).pack(
            side="left"
        )
        self.consent_text = self._text(self.pages[2])
        self.consent_text.pack(fill="both", expand=True)
        consent = ttk.Frame(self.pages[2])
        consent.pack(anchor="w", pady=10)
        ttk.Button(
            consent,
            text="Approva invio",
            command=lambda: self._run(capability_confirmation=True),
        ).pack(side="left")
        ttk.Button(
            consent, text="Continua solo in locale", command=self._force_local_and_run
        ).pack(side="left", padx=8)
        ttk.Button(consent, text="Torna indietro", command=lambda: self._show(1)).pack(
            side="left"
        )
        ttk.Label(
            self.pages[3], textvariable=self.status, font=("Segoe UI", 14, "bold")
        ).pack(anchor="w")
        self.progress = ttk.Progressbar(self.pages[3], mode="determinate", maximum=5)
        self.progress.pack(fill="x", pady=16)
        ttk.Label(
            self.pages[3],
            text="Analisi → preparazione locale → lavoro approvato → controllo → verifica finale",
        ).pack(anchor="w")
        ttk.Button(self.pages[3], text="Ferma", command=self._stop).pack(
            anchor="w", pady=12
        )
        self.result = self._text(self.pages[4])
        self.result.pack(fill="both", expand=True)
        workflow_actions = ttk.Frame(self.pages[4])
        workflow_actions.pack(anchor="w", pady=8)
        ttk.Button(workflow_actions, text="Riprendi", command=self._resume_workflow).pack(side="left")
        ttk.Button(workflow_actions, text="Riprova", command=self._retry_workflow).pack(side="left", padx=6)
        ttk.Button(workflow_actions, text="Rollback", command=self._rollback_workflow).pack(side="left")
        ttk.Button(workflow_actions, text="Apri output", command=self._open_workflow_output).pack(side="left", padx=6)
        ttk.Button(workflow_actions, text="Apri cartella", command=self._open_workflow_folder).pack(side="left")
        ttk.Button(workflow_actions, text="Apri log", command=self._open_workflow_log).pack(side="left", padx=6)
        ttk.Button(self.pages[4], text="Esporta", command=self._export_last).pack(
            anchor="w", pady=10
        )

    @staticmethod
    def _text(master: tk.Misc) -> tk.Text:
        return tk.Text(master, height=14, wrap="word", state="disabled")

    def _show(self, index: int) -> None:
        self.steps.select(index)

    def _analyse(self) -> None:
        objective = self.objective.get().strip()
        if not objective:
            messagebox.showerror(
                "Nuovo lavoro", "Descrivi prima il risultato desiderato", parent=self
            )
            self.recorder.record("Nuovo lavoro", "error", error="empty_objective")
            return
        if self._analysis_running:
            self.status.set("Sto già comprendendo la richiesta…")
            return
        self.recorder.record("Nuovo lavoro", "analyse_request")
        self.current_draft = None
        self.plan = None
        self._analysis_running = True
        self._analysis_request_id += 1
        request_id = self._analysis_request_id
        self.analysis_button.state(["disabled"])
        self.status.set("Sto comprendendo la richiesta…")
        self.progress.configure(mode="indeterminate")
        self.progress.start(12)
        self._show(3)
        threading.Thread(
            target=self._analyse_worker,
            args=(request_id, objective),
            daemon=True,
        ).start()

    def _analyse_worker(self, request_id: int, objective: str) -> None:
        started = time.monotonic()
        try:
            draft = self.controller.understand(objective)
            self._analysis_queue.put(("draft", request_id, draft))
        except Exception as exc:
            self._analysis_queue.put(("error", request_id, exc))
        finally:
            elapsed = time.monotonic() - started
            self.recorder.record(
                "Nuovo lavoro",
                "understanding_finished",
                elapsed_seconds=round(elapsed, 3),
            )

    def _poll_analysis_queue(self) -> None:
        try:
            while True:
                kind, request_id, value = self._analysis_queue.get_nowait()
                if request_id != self._analysis_request_id:
                    continue
                self._analysis_running = False
                self.analysis_button.state(["!disabled"])
                self.progress.stop()
                self.progress.configure(mode="determinate")
                self.progress["value"] = 0
                if kind == "error":
                    self.current_draft = None
                    self.status.set("Analisi non disponibile")
                    self.recorder.record(
                        "Nuovo lavoro",
                        "error",
                        error=type(value).__name__,
                    )
                    messagebox.showerror(
                        "LCO AI",
                        f"Comprensione non disponibile: {value}",
                        parent=self,
                    )
                    self._show(0)
                    continue
                if kind == "workflow" and isinstance(value, dict):
                    status = str(value.get("status", "UNKNOWN"))
                    run_id = str(value.get("run_id", "")).strip()
                    if run_id:
                        self._workflow_run_id = run_id
                    if status == "WAITING_USER":
                        self.status.set("Workflow in attesa di conferma")
                        self._set_text(
                            self.consent_text,
                            "Il workflow è pronto ma richiede la tua conferma.\n\n"
                            "Nessuna azione protetta è stata eseguita.",
                        )
                        self._show(2)
                        continue
                    self.status.set(f"Workflow: {status}")
                    artifacts = value.get("artifacts", [])
                    steps = value.get("steps", [])
                    completed_steps = sum(
                        1 for item in steps
                        if isinstance(item, dict) and item.get("status") in {"COMPLETED", "SKIPPED"}
                    ) if isinstance(steps, list) else 0
                    total_steps = len(steps) if isinstance(steps, list) else 0
                    self.progress.configure(maximum=max(total_steps, 1), mode="determinate")
                    self.progress["value"] = completed_steps
                    self._set_text(
                        self.result,
                        "Workflow con stato: "
                        + status
                        + "\n\nProvider: "
                        + str(value.get("provider", "AUTO"))
                        + "\nModello: "
                        + str(value.get("model", "AUTO"))
                        + "\nPasso corrente: "
                        + str(value.get("current_step_id", "nessuno"))
                        + "\nRetry: "
                        + str(value.get("retry_count", 0))
                        + "\n\nArtifact: "
                        + (", ".join(str(item) for item in artifacts) if isinstance(artifacts, list) else "nessuno")
                        + "\n\nRun ID: "
                        + str(value.get("run_id", "")),
                    )
                    self._show(4)
                    continue
                if isinstance(value, ConversationDraft):
                    self._apply_analysis_draft(value)
        except queue.Empty:
            pass
        try:
            self.after(75, self._poll_analysis_queue)
        except tk.TclError:
            pass

    def _apply_analysis_draft(self, draft: ConversationDraft) -> None:
        self.current_draft = draft
        objective = self.objective.get().strip()
        question = self._clean_optional_text(draft.question)
        deterministic_intent = classify_intent(objective)
        deterministic_capability = OpenClawCapabilityRouter._classify_impl(objective)
        executable = (
            draft.task_request is not None
            or deterministic_capability is not None
            or deterministic_intent.requested_action is not None
        )
        if draft.intent in {"chat", "clarify"} and not executable:
            response = self._visible_conversation_answer(draft, question)
            self.status.set("Serve una risposta" if question else "Risposta pronta")
            self._set_text(self.result, response)
            self._show(4)
            self.recorder.record(
                "Risultato",
                "conversation_response",
                completed=False,
            )
            return
        codex = (
            "Esecuzione orchestrata tramite il gestore selezionato da LCO AI"
            if draft.mode == "browser"
            else "Nessun utilizzo Codex"
        )
        confirmation_required = bool(
            draft.confirmation_required
            or (
                deterministic_capability is not None
                and deterministic_capability.requires_confirmation
            )
        )
        self.plan = WorkPlan(
            objective,
            self.mode,
            draft.summary,
            codex,
            draft.technical_summary[:500],
            requires_local_confirmation=confirmation_required,
        )
        actions = ", ".join(draft.actions) or "azione deterministica locale"
        success = "; ".join(draft.success_criteria) or "risultato concreto e verificato"
        plan_text = (
            "Piano operativo LCO AI\n"
            f"Obiettivo: {draft.summary}\n"
            f"Azioni previste: {actions}\n"
            f"Criteri di successo: {success}\n"
            f"Conferma richiesta: {'sì' if confirmation_required else 'no'}"
        )
        if question and not executable:
            plan_text += f"\n\nInformazione necessaria: {question}"
        self._set_text(self.plan_text, plan_text)
        self._refresh_workflow_preview(objective, plan_text)
        self._show(1)

    def _refresh_workflow_preview(self, objective: str, plan_text: str = "") -> None:
        preview_getter = getattr(self.controller, "workflow_preview", None)
        if preview_getter is None:
            return
        try:
            preview = preview_getter(
                objective,
                workspace=self.workspace_path.get().strip() or None,
                agent_id=self.agent_selection.get(),
                model=self.model_selection.get(),
                authorization_level=self.authorization_level.get(),
                notes=self.notes.get(),
                mode=self.office_mode.get(),
            )
            tools = ", ".join(str(item) for item in preview.get("tools", []))
            artifacts = ", ".join(str(item) for item in preview.get("artifacts", []))
            gates = ", ".join(str(item) for item in preview.get("human_gates", [])) or "SAFE_AUTO"
            summary = (
                f"Workflow: {preview.get('workflow_id', '')} · Agente: {preview.get('agent_id', '')}\n"
                f"Tool: {tools or 'nessuno'} · Artifact: {artifacts or 'nessuno'} · Gate: {gates}"
            )
            self.workflow_preview.set(summary)
            if plan_text:
                self._set_text(self.plan_text, plan_text + "\n\n" + summary)
        except Exception as exc:
            self.workflow_preview.set(f"Workflow non disponibile: {type(exc).__name__}")

    def _run_workflow(self, approval: bool) -> None:
        objective = self.objective.get().strip()
        starter = getattr(self.controller, "start_workflow", None)
        resumer = getattr(self.controller, "resume_workflow", None)
        if (approval and self._workflow_run_id and resumer is not None):
            self.status.set("Workflow in ripresa dopo conferma")
            request_id = self._analysis_request_id
            threading.Thread(
                target=self._workflow_resume_worker,
                args=(request_id, self._workflow_run_id),
                daemon=True,
            ).start()
            return
        if not objective or starter is None:
            self.status.set("Workflow non disponibile: descrivi prima il lavoro")
            return
        self._workflow_run_id = None
        self.status.set("Workflow in preparazione")
        request_id = self._analysis_request_id
        options = (
            self.workspace_path.get().strip() or None,
            self.agent_selection.get(),
            self.model_selection.get(),
            self.authorization_level.get(),
            self.notes.get(),
            self.office_mode.get(),
        )
        threading.Thread(target=self._workflow_worker, args=(request_id, objective, approval, options), daemon=True).start()

    def _workflow_worker(self, request_id: int, objective: str, approval: bool, options: tuple[str | None, str, str, str, str, str]) -> None:
        try:
            workspace, agent_id, model, authorization, notes, mode = options
            result = self.controller.start_workflow(
                objective,
                workspace=workspace,
                agent_id=agent_id,
                model=model,
                authorization_level=authorization,
                notes=notes,
                mode=mode,
                approval=approval,
            )
            self._analysis_queue.put(("workflow", request_id, result))
        except Exception as exc:
            self._analysis_queue.put(("error", request_id, exc))

    def _workflow_resume_worker(self, request_id: int, run_id: str) -> None:
        try:
            result = self.controller.resume_workflow(run_id, approval=True)
            self._analysis_queue.put(("workflow", request_id, result))
        except Exception as exc:
            self._analysis_queue.put(("error", request_id, exc))

    def _workflow_action(self, action: str) -> None:
        if not self._workflow_run_id:
            self.status.set("Nessun workflow selezionato")
            return
        request_id = self._analysis_request_id
        threading.Thread(
            target=self._workflow_action_worker,
            args=(request_id, self._workflow_run_id, action),
            daemon=True,
        ).start()

    def _workflow_action_worker(self, request_id: int, run_id: str, action: str) -> None:
        try:
            if action == "resume":
                result = self.controller.resume_workflow(run_id, approval=True)
            elif action == "retry":
                result = self.controller.retry_workflow(run_id, approval=True)
            elif action == "rollback":
                result = self.controller.rollback_workflow(run_id)
            else:
                raise ValueError(f"azione workflow non supportata: {action}")
            self._analysis_queue.put(("workflow", request_id, result))
        except Exception as exc:
            self._analysis_queue.put(("error", request_id, exc))

    def _resume_workflow(self) -> None:
        self._workflow_action("resume")

    def _retry_workflow(self) -> None:
        self._workflow_action("retry")

    def _rollback_workflow(self) -> None:
        self._workflow_action("rollback")

    def _open_workflow_output(self) -> None:
        if not self._workflow_run_id:
            return
        try:
            artifacts = self.controller.workflow_artifacts(self._workflow_run_id)
            path = str(artifacts[0].get("path", "")) if artifacts else ""
            if path and Path(path).is_file():
                os.startfile(path)
            else:
                self.status.set("Nessun output disponibile")
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.set(f"Output non disponibile: {type(exc).__name__}")

    def _open_workflow_folder(self) -> None:
        target = self.workspace_path.get().strip() or str(self.controller.application.config.workspace)
        try:
            os.startfile(Path(target).resolve())
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.set(f"Cartella non disponibile: {type(exc).__name__}")

    def _open_workflow_log(self) -> None:
        if not self._workflow_run_id:
            return
        target = self.controller.application.config.persistence_dir / "workflows" / "runs" / f"{self._workflow_run_id}.json"
        try:
            if target.is_file():
                os.startfile(target)
            else:
                self.status.set("Log non disponibile")
        except (OSError, RuntimeError, ValueError) as exc:
            self.status.set(f"Log non disponibile: {type(exc).__name__}")

    @staticmethod
    def _visible_conversation_answer(
        draft: ConversationDraft,
        question: str,
    ) -> str:
        response = str(draft.plain_response or draft.summary or "").strip()
        if not response:
            response = "Ho compreso la richiesta."
        if question and question.casefold() not in response.casefold():
            return f"{response}\n\n{question}"
        return response

    def _continue(self) -> None:
        self.recorder.record("Nuovo lavoro", "continue_to_consent")
        if self.current_draft is not None:
            question = self._clean_optional_text(self.current_draft.question)
            deterministic_intent = classify_intent(self.objective.get().strip())
            deterministic_capability = OpenClawCapabilityRouter._classify_impl(
                self.objective.get().strip()
            )
            executable = (
                self.current_draft.task_request is not None
                or deterministic_capability is not None
                or deterministic_intent.requested_action is not None
            )
            if question and not executable:
                self.status.set("Serve una risposta")
                self._set_text(
                    self.result,
                    self._visible_conversation_answer(self.current_draft, question),
                )
                self._show(4)
                return
        if self.plan and self.plan.needs_consent:
            self._set_text(
                self.consent_text,
                f"LCO sta per autorizzare il lavoro preparato:\n\n{self.plan.data_preview}\n\nDati protetti: credenziali e percorsi non necessari non vengono condivisi.\nOperazione governata e verificabile.",
            )
            self._show(2)
        else:
            self._run()

    def _force_local(self) -> None:
        self.recorder.record("Nuovo lavoro", "choose_local_only")
        self.mode = WorkMode.LOCAL_ONLY
        self._analyse()

    def _force_local_and_run(self) -> None:
        self.recorder.record("Consenso", "deny_consent", cancelled=True)
        self.mode = WorkMode.LOCAL_ONLY
        self._run()

    def _run(self, capability_confirmation: bool = False) -> None:
        self.recorder.record("Nuovo lavoro", "approve_or_run")
        objective = self.objective.get().strip()
        if not objective:
            messagebox.showerror(
                "Nuovo lavoro",
                "Descrivi prima il risultato desiderato",
                parent=self,
            )
            return
        if self.current_draft is None:
            try:
                self.current_draft = self.controller.understand(objective)
            except Exception as exc:
                self.status.set("Errore")
                self.recorder.record(
                    "Risultato",
                    "error",
                    error=type(exc).__name__,
                )
                messagebox.showerror("LCO AI", str(exc), parent=self)
                return
        draft = self.current_draft
        question = self._clean_optional_text(draft.question)
        deterministic_intent = classify_intent(objective)
        deterministic_capability = OpenClawCapabilityRouter._classify_impl(objective)
        task_request = draft.task_request
        executable = (
            task_request is not None
            or deterministic_capability is not None
            or deterministic_intent.requested_action is not None
        )
        if question and not executable:
            self.status.set("Serve una scelta")
            self._set_text(
                self.result,
                f"Nessuna azione eseguita.\n\n{question}",
            )
            self._show(4)
            self.recorder.record(
                "Risultato",
                "blocked_missing_information",
                completed=False,
            )
            return
        if not executable:
            self.status.set("Nessuna azione da eseguire")
            self._set_text(
                self.result,
                draft.plain_response
                or draft.summary
                or "La richiesta non ha prodotto un'azione eseguibile.",
            )
            self._show(4)
            self.recorder.record(
                "Risultato",
                "no_executable_task",
                completed=False,
            )
            return
        self._show(3)
        self.status.set("LCO sta lavorando…")
        self.progress["value"] = 2
        try:
            if task_request is not None:
                metadata = dict(task_request.metadata)
                metadata["capability_confirmation"] = capability_confirmation
                payload: dict[str, Any] = dict(
                    self.controller.run(
                        task_request.title,
                        handler=task_request.handler,
                        mode=str(
                            metadata.get(
                                "execution_mode",
                                self.mode.value,
                            )
                        ),
                        capability_confirmation=capability_confirmation,
                        metadata=metadata,
                    )
                )
            else:
                payload = dict(
                    self.controller.run(
                        objective,
                        mode=self.mode.value,
                        capability_confirmation=capability_confirmation,
                    )
                )
            result: dict[str, Any] = dict(payload.get("result") or {})
            raw_output = result.get("output")
            output: dict[str, Any] = (
                dict(raw_output)
                if isinstance(raw_output, dict)
                else {}
            )
            raw_output_verification = output.get("verification")
            output_verification: dict[str, Any] = (
                dict(raw_output_verification)
                if isinstance(raw_output_verification, dict)
                else {}
            )
            raw_top_verification = result.get("verification")
            top_verification: dict[str, Any] = (
                dict(raw_top_verification)
                if isinstance(raw_top_verification, dict)
                else {}
            )
            raw_outcome = payload.get("outcome")
            outcome: dict[str, Any] = (
                dict(raw_outcome)
                if isinstance(raw_outcome, dict)
                else {}
            )
            status = str(result.get("status", "UNKNOWN"))
            outcome_status = str(outcome.get("status", ""))
            verified = bool(
                output_verification.get("success")
                or top_verification.get("success")
                or outcome_status == "COMPLETED"
            )
            completed = status == "COMPLETED" and verified
            self.progress["value"] = 5
            self.status.set(
                "Completato e verificato"
                if completed
                else "Azione non completata"
            )
            if completed and output.get("human_result"):
                message = str(output["human_result"])
                details = output.get("details")
                if isinstance(details, dict) and details.get("url"):
                    message += "\n\nFonte: " + str(details["url"])
                message += "\n\nVerifica completata con successo."
            elif (
                output.get("requested_action") == "create_directory"
                and completed
            ):
                effect = (
                    "era già presente ed è stata verificata"
                    if output.get("action_state") == "ALREADY_EXISTS"
                    else "è stata creata correttamente"
                )
                message = (
                    "Operazione completata\n"
                    f"La cartella “{output.get('name', '')}” "
                    f"{effect} sul "
                    f"{output.get('location', 'Desktop').title()}.\n\n"
                    "Verifica completata con successo.\n"
                    "Esecuzione locale: nessun provider cloud utilizzato."
                    "\n\nDettagli tecnici disponibili tramite Esporta."
                )
            elif completed:
                meaningful = str(
                    result.get("summary", "")
                    or (task_request.summary if task_request is not None else draft.summary)
                ).strip()
                message = (
                    f"Operazione completata e verificata\n\n{meaningful}"
                    if meaningful
                    else "Operazione completata e verificata."
                )
            else:
                reason = str(
                    outcome.get("reason")
                    or result.get("summary")
                    or "manca una prova strutturata del risultato"
                ).strip()
                message = (
                    "Nessuna operazione è stata dichiarata completata.\n"
                    f"Stato esecuzione: {status}.\n"
                    f"Stato verifica: "
                    f"{outcome_status or 'NON_VERIFICATO'}.\n"
                    f"Motivo: {reason}"
                )
            self._set_text(
                self.result,
                message
                + "\n\nCronologia verificabile disponibile "
                "in I miei lavori.",
            )
            self._show(4)
            try:
                self.controller.conversation.record_result(
                    payload,
                    task_request=task_request,
                )
            except Exception:
                pass
            self.recorder.record(
                "Risultato",
                "scenario_complete",
                completed=completed,
            )
        except Exception as exc:
            self.status.set("Errore")
            self.recorder.record(
                "Risultato",
                "error",
                error=type(exc).__name__,
            )
            messagebox.showerror("LCO", str(exc), parent=self)

    @staticmethod
    def _clean_optional_text(value: object) -> str:
        if value is None:
            return ""
        text = str(value).strip()
        if text.casefold() in {"none", "null", "n/a", "na", "nessuna", "nessuno"}:
            return ""
        return text

    @staticmethod
    def _display_payload(payload: dict[str, Any]) -> dict[str, Any]:
        """Keep personal filesystem paths in the local audit, not in the result pane."""
        safe = json.loads(json.dumps(payload))
        result = safe.get("result")
        if not isinstance(result, dict):
            return safe
        output = result.get("output")
        if isinstance(output, dict):
            output.pop("resolved_path", None)
        return safe

    def _stop(self) -> None:
        if self._workflow_run_id:
            try:
                self.controller.stop_workflow(self._workflow_run_id)
            except Exception as exc:
                self.recorder.record("In corso", "stop_error", error=type(exc).__name__)
        self.status.set("Interrotto in sicurezza")
        self.recorder.record("In corso", "stop", cancelled=True)

    def _export_last(self) -> None:
        sessions = self.controller.sessions()
        if not sessions:
            return
        destination = (
            self.controller.application.config.persistence_dir
            / "exports"
            / f"session-{sessions[-1].session_id}.json"
        )
        self.controller.export_session(sessions[-1].session_id, destination)
        messagebox.showinfo(
            "Esporta", f"Report salvato in:\n{destination}", parent=self
        )

    @staticmethod
    def _set_text(widget: tk.Text, value: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", tk.END)
        widget.insert("1.0", value)
        widget.configure(state="disabled")
