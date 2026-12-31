"""Tk panel for the optional KnowledgeAssistant, with a queue-owned worker."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from pathlib import Path
from typing import cast
from uuid import uuid4

from lco.ai import (
    AssistantAnswer,
    DEFAULT_OLLAMA_ENDPOINT,
    KnowledgeAssistant,
    OllamaProvider,
    OllamaProviderConfig,
    PREFERRED_LOCAL_MODELS,
    PlanGenerationRequest,
    PlanGenerationResult,
    ProviderHealthState,
    ProviderUnavailableError,
    StructuredPlanGenerator,
)
from lco.ai.actions import (
    ActionAuditLog,
    ActionExecutor,
    ActionProposal,
    create_safe_registry,
)
from lco.ai.policy import PersistentActionAuditStore
from lco.ai.plan import (
    ActionPlan,
    ActionPlanStore,
    ActionStep,
    PlanApproval,
    PlanAudit,
    PlanExecutor,
    PlanValidator,
)
from lco.knowledge import KnowledgeIndexLoader


class AssistantPanel(ttk.Frame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=8)
        try:
            configured = OllamaProviderConfig.from_env()
            endpoint, model = configured.endpoint, configured.model
        except (ProviderUnavailableError, ValueError):
            endpoint, model = DEFAULT_OLLAMA_ENDPOINT, PREFERRED_LOCAL_MODELS[0]
        self._default_endpoint = endpoint
        self._default_model = model
        self.endpoint = tk.StringVar(value=self._default_endpoint)
        self.model = tk.StringVar(value=self._default_model)
        self.question = tk.StringVar()
        self.plan_objective = tk.StringVar()
        self.provider_status = tk.StringVar(value="LCO AI offline")
        self.remote_endpoint = tk.StringVar(value=f"Nodo AI remoto: {endpoint}")
        self.remote_model = tk.StringVar(value=f"Modello pronto: {model}")
        self.remote_state = tk.StringVar(value="Stato nodo: non verificato")
        self.remote_metrics = tk.StringVar(value="Latenza: n/d · VRAM: n/d · token/s: n/d")
        self.remote_last_check = tk.StringVar(value="Ultimo health check: mai")
        self.remote_last_error = tk.StringVar(value="Ultimo errore: nessuno")
        self._queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self._closed = False
        self._pulse_job: str | None = None
        self._pulse_on = False
        self._history: list[str] = []
        self.action_name = tk.StringVar(value="create_folder")
        self.action_path = tk.StringVar()
        self.action_status = tk.StringVar(value="Nessuna proposta LCO AI")
        self.action_registry = create_safe_registry(Path.cwd())
        self.action_store = PersistentActionAuditStore(
            Path(".lco-state") / "actions-audit.json"
        )
        self.action_executor = ActionExecutor(
            self.action_registry, ActionAuditLog(self.action_store)
        )
        self.current_proposal: ActionProposal | None = None
        self.plan_steps: list[ActionStep] = []
        self.current_plan: ActionPlan | None = None
        self.plan_store_dir = Path(".lco-state") / "action-plans"
        self._build()
        self.after(50, self._poll)

    def _build(self) -> None:
        self.pack(fill="both", expand=True)
        config = ttk.LabelFrame(self, text="LCO AI", padding=6)
        config.pack(fill="x")
        ttk.Label(config, text="Endpoint avanzato").grid(row=0, column=0, sticky="w")
        ttk.Entry(config, textvariable=self.endpoint, width=42).grid(
            row=0, column=1, padx=6, sticky="ew"
        )
        ttk.Label(config, text="Modello avanzato").grid(row=1, column=0, sticky="w")
        ttk.Entry(config, textvariable=self.model, width=42).grid(
            row=1, column=1, padx=6, sticky="ew"
        )
        self.health_dot = tk.Canvas(
            config, width=18, height=18, highlightthickness=0
        )
        self.health_dot.grid(row=0, column=2, padx=(8, 2))
        self._health_dot = self.health_dot.create_oval(
            3, 3, 15, 15, fill="#808080", outline=""
        )
        ttk.Label(config, textvariable=self.provider_status).grid(
            row=0, column=3, padx=4
        )
        ttk.Button(config, text="Controllo stato", command=self._health).grid(
            row=1, column=3, padx=8
        )
        config.columnconfigure(1, weight=1)
        remote = ttk.LabelFrame(self, text="Nodo AI remoto", padding=6)
        remote.pack(fill="x", pady=(6, 0))
        for row, variable in enumerate(
            (
                self.remote_endpoint,
                self.remote_model,
                self.remote_state,
                self.remote_metrics,
                self.remote_last_check,
                self.remote_last_error,
            )
        ):
            ttk.Label(remote, textvariable=variable).grid(
                row=row, column=0, sticky="w", pady=1
            )
        ttk.Label(
            self,
            text="Impostazioni avanzate LCO AI: i dettagli tecnici restano opzionali.",
        ).pack(anchor="w", pady=(8, 0))
        ttk.Label(self, text="LCO AI: Cosa vuoi che faccia il tuo assistente?").pack(anchor="w", pady=(10, 2))
        ttk.Entry(self, textvariable=self.question).pack(fill="x")
        ttk.Button(self, text="Invia a LCO AI", command=self._ask).pack(anchor="w", pady=6)
        ttk.Label(self, text="Obiettivo piano strutturato").pack(anchor="w")
        ttk.Entry(self, textvariable=self.plan_objective).pack(fill="x")
        ttk.Button(self, text="Genera piano (DRAFT)", command=self._generate_plan).pack(
            anchor="w", pady=4
        )
        ttk.Label(self, text="Risposta LCO AI").pack(anchor="w", pady=(6, 2))
        self.response = tk.Text(self, height=12, wrap="word", state="disabled")
        self.response.pack(fill="both", expand=True)
        ttk.Label(self, text="Cronologia locale").pack(anchor="w", pady=(6, 2))
        self.history = tk.Listbox(self, height=4)
        self.history.pack(fill="x")
        actions = ttk.LabelFrame(
            self, text="Azioni autorizzate (approvazione obbligatoria)", padding=6
        )
        actions.pack(fill="x", pady=(8, 0))
        ttk.Combobox(
            actions,
            textvariable=self.action_name,
            state="readonly",
            values=tuple(self.action_registry.handlers),
        ).grid(row=0, column=0, padx=4)
        ttk.Entry(actions, textvariable=self.action_path, width=42).grid(
            row=0, column=1, padx=4, sticky="ew"
        )
        ttk.Button(actions, text="Proponi", command=self._propose_action).grid(
            row=0, column=2, padx=4
        )
        ttk.Button(actions, text="Approva", command=self._approve_action).grid(
            row=0, column=3, padx=4
        )
        ttk.Button(actions, text="Rifiuta", command=self._reject_action).grid(
            row=0, column=4, padx=4
        )
        ttk.Label(actions, textvariable=self.action_status).grid(
            row=1, column=0, columnspan=5, sticky="w", pady=4
        )
        actions.columnconfigure(1, weight=1)
        ttk.Button(self, text="Aggiorna audit", command=self._refresh_audit).pack(
            anchor="w", pady=(6, 2)
        )
        ttk.Button(self, text="Esporta audit JSON", command=self._export_audit).pack(
            anchor="w"
        )
        self.audit_view = tk.Text(self, height=5, wrap="word", state="disabled")
        self.audit_view.pack(fill="x")
        plans = ttk.LabelFrame(self, text="Piani multi-step persistiti", padding=6)
        plans.pack(fill="both", expand=True, pady=(8, 0))
        self.plan_list = tk.Listbox(plans, height=4)
        self.plan_list.pack(fill="x")
        self.plan_list.bind(
            "<<ListboxSelect>>", lambda _event: self._load_selected_plan()
        )
        plan_buttons = ttk.Frame(plans)
        plan_buttons.pack(fill="x", pady=4)
        ttk.Button(
            plan_buttons, text="Aggiungi step", command=self._add_plan_step
        ).pack(side="left")
        ttk.Button(plan_buttons, text="Crea piano", command=self._create_plan).pack(
            side="left", padx=4
        )
        ttk.Button(plan_buttons, text="Approva", command=self._approve_plan).pack(
            side="left"
        )
        ttk.Button(plan_buttons, text="Rifiuta", command=self._reject_plan).pack(
            side="left", padx=4
        )
        ttk.Button(plan_buttons, text="Esegui piano", command=self._run_plan).pack(
            side="left"
        )
        self.plan_status = tk.StringVar(value="Nessun piano selezionato")
        ttk.Label(plans, textvariable=self.plan_status).pack(anchor="w")
        self._refresh_plans()

    def _config(self) -> OllamaProviderConfig:
        endpoint = self.endpoint.get().strip() or self._default_endpoint
        model = self.model.get().strip() or self._default_model
        if not endpoint or not model:
            raise ValueError("Endpoint e modello sono obbligatori")
        return OllamaProviderConfig(
            endpoint,
            model,
        )

    def _health(self) -> None:
        try:
            config = self._config()
        except ValueError as exc:
            messagebox.showerror("LCO AI", str(exc), parent=self)
            return
        threading.Thread(
            target=self._health_worker, args=(config,), daemon=True
        ).start()

    def _health_worker(self, config: OllamaProviderConfig) -> None:
        self._queue.put(
            (
                "health",
                {
                    "config": {"endpoint": config.endpoint, "model": config.model},
                    "health": OllamaProvider(config).probe_health(run_inference=True).as_dict(),
                },
            )
        )

    def _ask(self) -> None:
        question = self.question.get().strip()
        if not question:
            messagebox.showerror("LCO AI", "Inserisci una domanda", parent=self)
            return
        try:
            config = self._config()
        except ValueError as exc:
            messagebox.showerror("LCO AI", str(exc), parent=self)
            return
        self.provider_status.set("LCO AI in esecuzione...")
        self._start_pulse()
        threading.Thread(
            target=self._ask_worker, args=(config, question), daemon=True
        ).start()

    def _ask_worker(self, config: OllamaProviderConfig, question: str) -> None:
        provider = OllamaProvider(config)
        assistant = KnowledgeAssistant(KnowledgeIndexLoader(), provider)
        try:
            self._queue.put(("answer", assistant.ask(question)))
        except (ProviderUnavailableError, ValueError) as exc:
            self._queue.put(("error", str(exc)))

    def _poll(self) -> None:
        if self._closed:
            return
        try:
            kind, value = self._queue.get_nowait()
        except queue.Empty:
            self.after(50, self._poll)
            return
        if kind == "health":
            data = cast(dict[str, object], value)
            config_data = cast(dict[str, object], data.get("config", {}))
            health_data = cast(dict[str, object], data.get("health", {}))
            state = str(health_data.get("state", ProviderHealthState.UNKNOWN.value))
            messages = {
                ProviderHealthState.READY.value: "LCO AI pronta",
                ProviderHealthState.WORKING.value: "LCO AI sta elaborando",
                ProviderHealthState.LOADING.value: "LCO AI sta caricando",
                ProviderHealthState.DEGRADED_CPU.value: "LCO AI disponibile · prestazioni ridotte",
                ProviderHealthState.OFFLINE.value: "LCO AI non disponibile",
                ProviderHealthState.UNKNOWN.value: "LCO AI da verificare",
            }
            colors = {
                ProviderHealthState.READY.value: "#1f9d55",
                ProviderHealthState.WORKING.value: "#1f9d55",
                ProviderHealthState.LOADING.value: "#e0a800",
                ProviderHealthState.DEGRADED_CPU.value: "#e67e22",
                ProviderHealthState.OFFLINE.value: "#c0392b",
                ProviderHealthState.UNKNOWN.value: "#808080",
            }
            endpoint = str(config_data.get("endpoint", self._default_endpoint))
            model = str(config_data.get("model", self._default_model))
            self.remote_endpoint.set(f"Nodo AI remoto: {endpoint}")
            self.remote_model.set(f"Modello pronto: {model}")
            self.remote_state.set(
                f"Stato nodo: {messages.get(state, messages['UNKNOWN'])}"
            )
            latency = health_data.get("latency_ms", "n/d")
            tokens_per_second = health_data.get("tokens_per_second", "n/d")
            size_vram = health_data.get("size_vram_bytes", 0)
            vram_text = (
                f"{int(size_vram) / 1024**3:.1f} GB"
                if isinstance(size_vram, int) and size_vram > 0
                else "n/d"
            )
            self.remote_metrics.set(
                f"Latenza: {latency} ms · VRAM: {vram_text} · token/s: {tokens_per_second}"
            )
            self.remote_last_check.set(
                f"Ultimo health check: {health_data.get('version', 'n/d')} · backend: {health_data.get('backend', 'n/d')}"
            )
            last_error = str(health_data.get("last_error", "")).strip() or "nessuno"
            self.remote_last_error.set(f"Ultimo errore: {last_error}")
            self.provider_status.set(messages.get(state, messages["UNKNOWN"]))
            self._stop_pulse()
            self.health_dot.itemconfigure(
                self._health_dot, fill=colors.get(state, colors["UNKNOWN"])
            )
        elif kind == "answer":
            answer = cast(AssistantAnswer, value)
            self._stop_pulse()
            self.provider_status.set(
                "LCO AI online" if not answer.fallback else "LCO AI offline · fallback locale"
            )
            self.remote_state.set(
                "Stato nodo: LCO AI online" if not answer.fallback else "Stato nodo: fallback locale"
            )
            self.response.configure(state="normal")
            self.response.delete("1.0", tk.END)
            self.response.insert(
                "1.0", answer.answer + "\n\nCitazioni:\n" + "\n".join(answer.citations)
            )
            self.response.configure(state="disabled")
            self._history.append(self.question.get())
            self.history.insert(tk.END, self.question.get())
        elif kind == "action":
            proposal, result = cast(tuple[ActionProposal, str], value)
            self.action_status.set(f"{proposal.state.value}: {result}")
            self._refresh_audit()
        elif kind == "plan":
            plan = cast(ActionPlan, value)
            self.current_plan = plan
            ActionPlanStore(self.plan_store_dir / f"{plan.plan_id}.json").save(plan)
            self.plan_status.set(
                f"{plan.plan_id}: {plan.state.value} | "
                + ", ".join(f"{step.state}:{step.result}" for step in plan.steps)
            )
            self._refresh_plans()
            self._refresh_audit()
        elif kind == "generated-plan":
            generated_result = cast(PlanGenerationResult, value)
            if generated_result.plan is None:
                report = generated_result.validation_report
                kinds = ",".join(report.error_kinds) if report else "unknown"
                self.plan_status.set(
                    "Generazione rifiutata [" + kinds + "]: " + generated_result.reason
                )
            else:
                self.current_plan = generated_result.plan
                sources = (
                    ", ".join(generated_result.trace.citations)
                    if generated_result.trace
                    else "nessuna fonte"
                )
                repaired = (
                    " | riparato (1 tentativo)"
                    if generated_result.repair_attempted
                    else ""
                )
                self.plan_status.set(
                    f"DRAFT generato: {len(generated_result.plan.steps)} step | fonti: {sources}{repaired} | approvazione richiesta"
                )
        else:
            self.provider_status.set("LCO AI offline · fallback locale")
            self._stop_pulse()
            self.remote_state.set("Stato nodo: non disponibile")
            self.remote_last_error.set("Ultimo errore: provider offline")
            self.health_dot.itemconfigure(self._health_dot, fill="#c0392b")
        self.after(50, self._poll)

    def _start_pulse(self) -> None:
        if self._pulse_job is not None:
            return
        self._pulse_on = True
        self._pulse_tick()

    def _pulse_tick(self) -> None:
        if self._closed or not self._pulse_on:
            return
        current = self.health_dot.itemcget(self._health_dot, "fill")
        self.health_dot.itemconfigure(
            self._health_dot, fill="#1f9d55" if current != "#2ecc71" else "#2ecc71"
        )
        self._pulse_job = self.after(250, self._pulse_tick)

    def _stop_pulse(self) -> None:
        self._pulse_on = False
        if self._pulse_job is not None:
            try:
                self.after_cancel(self._pulse_job)
            except tk.TclError:
                pass
            self._pulse_job = None

    def _propose_action(self) -> None:
        parameters = (
            {"path": self.action_path.get().strip()}
            if self.action_name.get() in {"create_folder", "open_data_folder"}
            else {}
        )
        try:
            self.current_proposal = self.action_registry.propose(
                self.action_name.get(),
                parameters,
                f"Esegui {self.action_name.get()}",
                "MEDIUM" if parameters else "LOW",
            )
            self.action_status.set(
                f"PROPOSED: rischio={self.current_proposal.risk} parametri={parameters}"
            )
        except Exception as exc:
            messagebox.showerror("LCO AI", str(exc), parent=self)

    def _approve_action(self) -> None:
        if self.current_proposal is None:
            messagebox.showerror(
                "LCO AI", "Crea prima una proposta", parent=self
            )
            return
        if self.current_proposal.name in {
            "create_folder",
            "open_data_folder",
        } and not messagebox.askyesno(
            "Conferma filesystem",
            "Confermi l'azione sul percorso indicato?",
            parent=self,
        ):
            return
        try:
            approved = self.action_executor.approve(self.current_proposal)
        except Exception as exc:
            messagebox.showerror("LCO AI", str(exc), parent=self)
            return
        self.action_status.set("APPROVED: esecuzione in corso...")
        threading.Thread(
            target=self._execute_action_worker, args=(approved,), daemon=True
        ).start()

    def _execute_action_worker(self, proposal: ActionProposal) -> None:
        self._queue.put(("action", self.action_executor.execute(proposal)))

    def _reject_action(self) -> None:
        if self.current_proposal is None:
            return
        try:
            rejected = self.action_executor.reject(self.current_proposal)
            self.current_proposal = rejected
            self.action_status.set("REJECTED")
        except Exception as exc:
            messagebox.showerror("LCO AI", str(exc), parent=self)

    def _refresh_audit(self) -> None:
        lines = [
            f"{entry.timestamp} {entry.action} {entry.state}: {entry.detail}"
            for entry in self.action_store.records()
        ]
        self.audit_view.configure(state="normal")
        self.audit_view.delete("1.0", tk.END)
        self.audit_view.insert("1.0", "\n".join(lines) or "Nessun evento")
        self.audit_view.configure(state="disabled")

    def _add_plan_step(self) -> None:
        parameters = (
            {"path": self.action_path.get().strip()}
            if self.action_name.get() in {"create_folder", "open_data_folder"}
            else {}
        )
        try:
            decision = self.action_executor.policy.decide(self.action_name.get())
            if not decision.allowed:
                raise ValueError(decision.reason)
            self.action_steps_append(
                ActionStep(
                    str(uuid4()), self.action_name.get(), parameters, decision.risk
                )
            )
            self.plan_status.set(f"Step aggiunti: {len(self.plan_steps)}")
        except Exception as exc:
            messagebox.showerror("Piano", str(exc), parent=self)

    def action_steps_append(self, step: ActionStep) -> None:
        self.plan_steps.append(step)

    def _create_plan(self) -> None:
        if not self.plan_steps:
            messagebox.showerror("Piano", "Aggiungi almeno uno step", parent=self)
            return
        try:
            plan = ActionPlan(str(uuid4()), list(self.plan_steps))
            PlanValidator(self.action_registry, self.action_executor.policy).validate(
                plan
            )
            ActionPlanStore(self.plan_store_dir / f"{plan.plan_id}.json").save(plan)
            self.current_plan = plan
            self.plan_steps = []
            self._refresh_plans()
            self.plan_status.set(
                f"{plan.plan_id}: {plan.state.value} ({len(plan.steps)} step)"
            )
        except Exception as exc:
            messagebox.showerror("Piano", str(exc), parent=self)

    def _refresh_plans(self) -> None:
        self.plan_list.delete(0, tk.END)
        if self.plan_store_dir.exists():
            for path in sorted(self.plan_store_dir.glob("*.json")):
                try:
                    plan = ActionPlanStore(path).load()
                    self.plan_list.insert(
                        tk.END,
                        f"{plan.plan_id}  {plan.state.value}  {len(plan.steps)} step",
                    )
                except (OSError, ValueError):
                    continue

    def _load_selected_plan(self) -> None:
        selection = self.plan_list.curselection()
        if not selection:
            return
        plan_id = self.plan_list.get(selection[0]).split()[0]
        try:
            self.current_plan = ActionPlanStore(
                self.plan_store_dir / f"{plan_id}.json"
            ).load()
            detail = ", ".join(
                f"{step.action}:{step.risk.value}:{step.state}"
                for step in self.current_plan.steps
            )
            self.plan_status.set(
                f"{self.current_plan.plan_id}: {self.current_plan.state.value} | {detail}"
            )
        except (OSError, ValueError) as exc:
            messagebox.showerror("Piano", str(exc), parent=self)

    def _approve_plan(self) -> None:
        if self.current_plan is None:
            return
        try:
            PlanApproval.approve(self.current_plan)
            ActionPlanStore(
                self.plan_store_dir / f"{self.current_plan.plan_id}.json"
            ).save(self.current_plan)
            self.plan_status.set(f"{self.current_plan.plan_id}: APPROVED")
            self._refresh_plans()
        except ValueError as exc:
            messagebox.showerror("Piano", str(exc), parent=self)

    def _reject_plan(self) -> None:
        if self.current_plan is None:
            return
        try:
            PlanApproval.reject(self.current_plan)
            ActionPlanStore(
                self.plan_store_dir / f"{self.current_plan.plan_id}.json"
            ).save(self.current_plan)
            self.plan_status.set(f"{self.current_plan.plan_id}: REJECTED")
            self._refresh_plans()
        except ValueError as exc:
            messagebox.showerror("Piano", str(exc), parent=self)

    def _run_plan(self) -> None:
        if self.current_plan is None:
            return
        if not messagebox.askyesno(
            "Conferma piano", "Confermi l'esecuzione di tutti gli step?", parent=self
        ):
            return
        plan = self.current_plan
        self.plan_status.set(f"{plan.plan_id}: RUNNING")
        threading.Thread(
            target=self._run_plan_worker, args=(plan,), daemon=True
        ).start()

    def _run_plan_worker(self, plan: ActionPlan) -> None:
        result = PlanExecutor(self.action_executor, PlanAudit(self.action_store)).run(
            plan, confirmations=2
        )
        self._queue.put(("plan", result))

    def _generate_plan(self) -> None:
        objective = self.plan_objective.get().strip()
        if not objective:
            messagebox.showerror("Piano", "Inserisci un obiettivo", parent=self)
            return
        try:
            config = self._config()
        except ValueError as exc:
            messagebox.showerror("Piano", str(exc), parent=self)
            return
        threading.Thread(
            target=self._generate_plan_worker, args=(config, objective), daemon=True
        ).start()

    def _generate_plan_worker(
        self, config: OllamaProviderConfig, objective: str
    ) -> None:
        result = StructuredPlanGenerator(
            OllamaProvider(config), self.action_registry, KnowledgeIndexLoader()
        ).generate(PlanGenerationRequest(objective))
        self._queue.put(("generated-plan", result))

    def _export_audit(self) -> None:
        destination = self.action_store.path.with_name("actions-audit-export.json")
        self.action_store.export(destination)
        self.action_status.set(f"Audit esportato: {destination}")

    def close(self) -> None:
        self._closed = True
