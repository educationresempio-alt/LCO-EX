"""Advanced resource view; worker threads never touch Tk widgets."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk
from typing import cast

from lco.ai import OllamaProvider, OllamaProviderConfig, ProviderHealthState
from lco.local_intelligence import (
    HardwareProfile,
    LocalIntelligenceResourceManager,
    LocalModelRouter,
    LocalTaskKind,
    ModelRoutingDecision,
    OperationalProfile,
    PersistentIntelligenceTaskQueue,
    QueueTaskState,
    ResourceManagerConfig,
    TaskResourceDemand,
)


class LocalIntelligenceView(ttk.Frame):
    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, padding=10)
        config = OllamaProviderConfig.from_env()
        self.manager = LocalIntelligenceResourceManager(
            ResourceManagerConfig(
                state_path=Path(".lco-state/local-intelligence/hardware-profile.json"),
                ollama_endpoint=config.endpoint,
            )
        )
        self.router = LocalModelRouter(self.manager, preferred_model="gemma3:12b")
        self.results: queue.Queue[tuple[str, object]] = queue.Queue()
        self.closed = False
        self.profile = tk.StringVar(value=OperationalProfile.BALANCED.value)
        self.summary = tk.StringVar(value="Pronto per rilevare le risorse.")
        self.local_summary = tk.StringVar(value="PC LOCALE: in attesa di rilevazione.")
        self.remote_summary = tk.StringVar(value="NODO AI REMOTO: non verificato.")
        self.status = tk.StringVar(value="Pronto")
        ttk.Label(self, text="Prestazioni e dettagli", font=("Segoe UI", 14, "bold")).pack(
            anchor="w"
        )
        ttk.Label(
            self,
            text=(
                "LCO AI adatta contesto, parallelismo e verifiche mantenendo "
                "una riserva per Windows e per l'arresto immediato."
            ),
            wraplength=760,
        ).pack(anchor="w", pady=(4, 8))
        ttk.Label(self, textvariable=self.local_summary, wraplength=760).pack(
            anchor="w", pady=(0, 2)
        )
        ttk.Label(self, textvariable=self.remote_summary, wraplength=760).pack(
            anchor="w", pady=(0, 8)
        )
        controls = ttk.Frame(self)
        controls.pack(fill="x")
        ttk.Label(controls, text="Profilo:").pack(side="left")
        ttk.Combobox(
            controls,
            textvariable=self.profile,
            values=[item.value for item in OperationalProfile],
            state="readonly",
            width=22,
        ).pack(side="left", padx=6)
        ttk.Button(controls, text="Rileva risorse", command=self.refresh_async).pack(
            side="left"
        )
        ttk.Button(controls, text="Pausa coda", command=self.pause_queue).pack(
            side="left", padx=6
        )
        ttk.Label(self, textvariable=self.status).pack(anchor="w", pady=(8, 2))
        ttk.Label(self, textvariable=self.summary, wraplength=760).pack(
            anchor="w", fill="x"
        )
        self.details = tk.Text(self, height=18, width=96, state="disabled")
        self.details.pack(fill="both", expand=True, pady=(8, 0))
        self.after(100, self._drain)

    def refresh_async(self) -> None:
        self.status.set("Rilevo hardware e modelli autorizzati...")
        selected_profile = self.profile.get()
        threading.Thread(
            target=self._refresh_worker,
            args=(selected_profile,),
            daemon=True,
        ).start()

    def _refresh_worker(self, selected_profile: str) -> None:
        try:
            profile = self.manager.refresh(
                task_demand=TaskResourceDemand(LocalTaskKind.GENERAL, complexity=2)
            )
            remote_config = OllamaProviderConfig.from_env()
            remote_health = OllamaProvider(remote_config).probe_health(run_inference=True)
            decision = self.router.route(
                TaskResourceDemand(
                    LocalTaskKind.GENERAL,
                    complexity=3,
                    structured_output=True,
                ),
                OperationalProfile(selected_profile),
                profile,
            )
            self.results.put(
                ("profile", (profile, decision, remote_config, remote_health))
            )
        except Exception as exc:
            self.results.put(("error", str(exc)))

    def _drain(self) -> None:
        if self.closed:
            return
        try:
            while True:
                kind, value = self.results.get_nowait()
                if kind == "error":
                    self.status.set(f"Errore: {value}")
                    continue
                profile, decision, remote_config, remote_health = cast(
                    tuple[
                        HardwareProfile,
                        ModelRoutingDecision,
                        OllamaProviderConfig,
                        object,
                    ],
                    value,
                )
                remote_health_dict = cast(
                    dict[str, object],
                    remote_health.as_dict()
                    if hasattr(remote_health, "as_dict")
                    else {},
                )
                self.status.set("Risorse aggiornate")
                ram_total = (
                    f"{profile.ram_total_bytes / 1024**3:.1f} GB"
                    if profile.ram_total_bytes
                    else "non disponibile"
                )
                ram_free = (
                    f"{profile.ram_available_bytes / 1024**3:.1f} GB"
                    if profile.ram_available_bytes
                    else "non disponibile"
                )
                self.summary.set(
                    f"CPU {profile.physical_cores or '?'} core / "
                    f"{profile.logical_threads} thread · RAM {ram_free} libera "
                    f"su {ram_total} · LCO AI "
                    f"{'online' if profile.ollama_available else 'offline'} · "
                    f"{profile.recommended_workers} worker consigliati"
                )
                self.local_summary.set(
                    "PC LOCALE: "
                    f"CPU {profile.cpu_name} · "
                    f"RAM {ram_free} su {ram_total} · "
                    f"GPU {len(profile.gpus)} · "
                    f"carico browser/desktop sotto controllo · "
                    f"worker consigliati {profile.recommended_workers}"
                )
                remote_state = str(
                    remote_health_dict.get("state", ProviderHealthState.UNKNOWN.value)
                )
                remote_latency = remote_health_dict.get("latency_ms", "n/d")
                remote_tps = remote_health_dict.get("tokens_per_second", "n/d")
                remote_vram_value = remote_health_dict.get("size_vram_bytes", 0)
                remote_vram = (
                    f"{int(remote_vram_value) / 1024**3:.1f} GB"
                    if isinstance(remote_vram_value, int) and remote_vram_value > 0
                    else "n/d"
                )
                remote_backend = str(remote_health_dict.get("backend", "n/d"))
                remote_error = (
                    str(remote_health_dict.get("last_error", "")).strip() or "nessuno"
                )
                self.remote_summary.set(
                    "NODO AI REMOTO: "
                    f"{remote_config.endpoint} · "
                    f"{remote_config.model} · "
                    f"stato {remote_state} · "
                    f"backend {remote_backend} · "
                    f"latenza {remote_latency} ms · "
                    f"VRAM {remote_vram} · "
                    f"token/s {remote_tps} · "
                    f"ultimo health check {remote_health_dict.get('version', 'n/d')} · "
                    f"ultimo errore {remote_error}"
                )
                technical = decision.as_dict(technical=True)
                gpu_lines = [
                    f"{item.name}: {((item.vram_free_bytes or 0) / 1024**3):.1f} GB VRAM libera"
                    for item in profile.gpus
                ] or ["GPU: metriche non disponibili"]
                model_lines = [
                    f"{item.name}: {item.size_bytes or 'dimensione ignota'} byte"
                    for item in profile.models
                ]
                lines = [
                    f"Piattaforma: {profile.platform}",
                    f"CPU: {profile.cpu_name}",
                    *gpu_lines,
                    f"Provider locale: {profile.ollama_version or 'versione non disponibile'}",
                    "Modelli installati:",
                    *(f"  • {item}" for item in model_lines),
                    f"Router: {technical['model']}",
                    f"Profilo: {technical['profile']}",
                    f"Contesto: {technical['options']['num_ctx']} token",
                    f"Thread: {technical['options']['num_thread']}",
                    f"Batch: {technical['options']['num_batch']}",
                    f"Coda: {PersistentIntelligenceTaskQueue().metrics()}",
                    *(f"Avviso: {item}" for item in profile.warnings),
                ]
                self.details.configure(state="normal")
                self.details.delete("1.0", "end")
                self.details.insert("1.0", "\n".join(lines))
                self.details.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def pause_queue(self) -> None:
        queue_state = PersistentIntelligenceTaskQueue()
        running = next(
            (task for task in queue_state.tasks() if task.state.value == "RUNNING"),
            None,
        )
        if running is None:
            self.status.set("Nessuna attivita in esecuzione.")
            return
        queue_state.transition(running.task_id, QueueTaskState.PAUSED)
        self.status.set(f"Attivita {running.task_id} in pausa.")

    def close(self) -> None:
        self.closed = True
