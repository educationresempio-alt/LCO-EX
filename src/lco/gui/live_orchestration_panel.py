"""Non-blocking live dashboard for governed provider orchestration."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

from lco.orchestration.live import (
    ErrorClass,
    LiveOrchestrationService,
    ProviderId,
)


def dashboard_rows(payload: dict[str, Any]) -> list[tuple[str, str, str, str, str, str, str, str]]:
    """Stable projection used by the Tk tree and its contract tests."""
    rows: list[tuple[str, str, str, str, str, str, str, str]] = []
    for job in payload.get("suspended_jobs", []):
        rows.append(
            (
                str(job.get("job_id", "")),
                str(job.get("state", "")),
                str(job.get("provider_id") or "non assegnato"),
                str(job.get("phase", "")),
                str(job.get("objective", ""))[:80],
                f"{job.get('progress_percent', 0)}%",
                str((job.get("checkpoints") or [{}])[-1].get("reason", "nessun checkpoint")),
                str(job.get("recommended_action", "")),
            )
        )
    return rows


class LiveOrchestrationPanel(ttk.Frame):
    """Polling-only Tk surface: provider discovery runs on a worker thread."""

    POLL_MS = 2_500

    def __init__(
        self,
        master: tk.Misc,
        service: LiveOrchestrationService | None = None,
        state_root: Path | None = None,
    ) -> None:
        super().__init__(master, padding=14)
        self.service = service or LiveOrchestrationService(state_root)
        self._results: queue.Queue[dict[str, Any] | Exception] = queue.Queue()
        self._refreshing = False
        self._closed = False
        self._after_id: str | None = None
        self.summary = tk.StringVar(value="Aggiornamento provider in corso…")
        self.provider_text = {
            provider: tk.StringVar(value=f"{provider.value.title()}: non verificato")
            for provider in ProviderId
        }
        self._build()
        self.refresh()
        self._poll_results()

    def _build(self) -> None:
        ttk.Label(self, text="Orchestrazione modelli", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(
            self,
            text="LCO coordina provider disponibili; nessun provider può completare un lavoro senza verifica locale.",
            wraplength=760,
        ).pack(anchor="w", pady=(4, 10))
        cards = ttk.Frame(self)
        cards.pack(fill="x")
        for provider in ProviderId:
            card = ttk.LabelFrame(cards, text=provider.value.title(), padding=8)
            card.pack(side="left", fill="x", expand=True, padx=4)
            ttk.Label(card, textvariable=self.provider_text[provider], wraplength=220).pack(anchor="w")
        ttk.Label(self, textvariable=self.summary).pack(anchor="w", pady=10)
        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(0, 8))
        ttk.Button(actions, text="Aggiorna", command=self.refresh).pack(side="left")
        ttk.Button(actions, text="Pausa", command=self.pause_selected).pack(side="left", padx=5)
        ttk.Button(actions, text="Riprendi", command=self.resume_selected).pack(side="left", padx=5)
        ttk.Button(actions, text="Riassegna locale", command=self.reassign_local).pack(side="left", padx=5)
        ttk.Button(actions, text="Rollback", command=self.rollback_selected).pack(side="left", padx=5)
        self.jobs = ttk.Treeview(self, columns=("state", "provider", "phase", "task", "progress", "checkpoint", "action"), show="headings", height=10)
        self.jobs.heading("state", text="Stato")
        self.jobs.heading("provider", text="Provider")
        self.jobs.heading("phase", text="Fase")
        self.jobs.heading("task", text="Task")
        self.jobs.heading("progress", text="Progresso")
        self.jobs.heading("checkpoint", text="Checkpoint")
        self.jobs.heading("action", text="Azione consigliata")
        self.jobs.column("state", width=190)
        self.jobs.column("provider", width=120)
        self.jobs.column("phase", width=155)
        self.jobs.column("task", width=230)
        self.jobs.column("progress", width=80)
        self.jobs.column("checkpoint", width=180)
        self.jobs.column("action", width=430)
        self.jobs.pack(fill="both", expand=True)

    def refresh(self) -> None:
        if self._closed or self._refreshing:
            return
        self._refreshing = True
        threading.Thread(target=self._load_status, daemon=True).start()

    def _load_status(self) -> None:
        try:
            self._results.put(self.service.status())
        except Exception as exc:  # surfaced on the UI thread without suppressing the error
            self._results.put(exc)

    def _poll_results(self) -> None:
        if self._closed:
            return
        try:
            result = self._results.get_nowait()
        except queue.Empty:
            result = None
        if result is not None:
            self._refreshing = False
            if isinstance(result, Exception):
                self.summary.set(f"Stato non disponibile: {type(result).__name__}")
            else:
                self._apply(result)
        self._after_id = self.after(200, self._poll_results)

    def _apply(self, payload: dict[str, Any]) -> None:
        for provider in ProviderId:
            provider_payload = dict(payload.get("providers", {}).get(provider.value, {}))
            availability = "disponibile" if provider_payload.get("available") else "non disponibile"
            version = provider_payload.get("version") or "versione non rilevata"
            latency = dict(provider_payload.get("latency_ms", {})).get("value")
            speed = dict(provider_payload.get("speed", {}))
            speed_value = speed.get("value")
            speed_kind = speed.get("kind", "UNAVAILABLE")
            heartbeat = provider_payload.get("heartbeat_at", "N/D")
            self.provider_text[provider].set(
                f"{provider.value.title()}: {availability} · {version} · latenza {latency if latency is not None else 'N/D'} ms · velocità {speed_value if speed_value is not None else 'N/D'} ({speed_kind}) · heartbeat {heartbeat}"
            )
        summary = dict(payload.get("summary", {}))
        self.summary.set(
            f"Lavori: {summary.get('total', 0)} · attivi: {summary.get('active', 0)} · sospesi: {summary.get('suspended', 0)} · completati: {summary.get('completed', 0)}"
        )
        for tree_item in self.jobs.get_children():
            self.jobs.delete(tree_item)
        for job_id, state, provider_name, phase, task, progress, checkpoint, action in dashboard_rows(payload):
            self.jobs.insert("", "end", iid=job_id, values=(state, provider_name, phase, task, progress, checkpoint, action))

    def _selected_job(self) -> str | None:
        selection = self.jobs.selection()
        if not selection:
            messagebox.showinfo("Orchestrazione", "Seleziona un lavoro sospeso.", parent=self)
            return None
        return selection[0]

    def pause_selected(self) -> None:
        job_id = self._selected_job()
        if job_id:
            self.service.engine.pause(job_id, ErrorClass.TOOL_ERROR)
            self.refresh()

    def resume_selected(self) -> None:
        job_id = self._selected_job()
        if job_id:
            self.service.engine.resume(job_id)
            self.refresh()

    def reassign_local(self) -> None:
        job_id = self._selected_job()
        if job_id:
            self.service.engine.reassign(job_id, ProviderId.LOCAL)
            self.refresh()

    def rollback_selected(self) -> None:
        job_id = self._selected_job()
        if job_id:
            self.service.engine.rollback(job_id)
            self.refresh()

    def destroy(self) -> None:
        self._closed = True
        if self._after_id:
            self.after_cancel(self._after_id)
        super().destroy()
