"""Persistent DevelopmentSupervisor loop for Codex-driven development."""
from __future__ import annotations

import json
import logging
from logging.handlers import RotatingFileHandler
import os
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from .collector import CollectedResult, ResultCollector
from .durability import AtomicStateStore
from .models import (
    CodexRun,
    CodexRunStatus,
    SupervisorBudget,
    SupervisorDecisionType,
    SupervisorLoopState,
    SupervisorLoopStatus,
    hash_file,
    utc_now,
)
from .prompts import PromptDiscovery, PromptDiscoveryError
from .monitor import ResourceMonitor, ResourceSample
from .runner import CodexRunnerConfig, NonInteractiveCodexRunner
from .summary import write_session_summary


class DevelopmentSupervisor:
    """Advance/fix/harden a sequence of Codex prompts within finite budgets."""

    def __init__(
        self,
        root: str | Path,
        *,
        state_dir: str | Path | None = None,
        budget: SupervisorBudget | None = None,
        runner: Any | None = None,
        unattended: bool = False,
        persist_session: bool = False,
        stop_path: str | Path | None = None,
        log_dir: str | Path | None = None,
    ) -> None:
        self.root = Path(root).expanduser().resolve()
        self.state_dir = (Path(state_dir) if state_dir is not None else self.root / ".lco-state" / "codex-supervisor").expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.budget = (budget or SupervisorBudget()).validate()
        self.state_path = self.state_dir / "loop-state.json"
        self.stop_path = Path(stop_path).expanduser().resolve() if stop_path is not None else self.state_dir / "stop.request"
        self.log_dir = (Path(log_dir).expanduser().resolve() if log_dir is not None else self.state_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.log_dir / "development-supervisor.log"
        self.journal_path = self.state_dir / "loop-state.journal.jsonl"
        self.state_store = AtomicStateStore(self.state_path, journal_path=self.journal_path)
        self.unattended = unattended
        self.persist_session = persist_session
        self.resource_monitor = ResourceMonitor()
        self.resource_samples: list[ResourceSample] = []
        self._last_resource_sample_time = 0.0
        self._last_resource_sample: ResourceSample | None = None
        self._started_monotonic: float | None = None
        self._persistence_failed = False
        self._stop_event = threading.Event()
        self._state_lock = threading.RLock()
        self.runner = runner or NonInteractiveCodexRunner(
            self.state_dir / "runs",
            config=CodexRunnerConfig(self.budget, persist_session=persist_session),
        )
        self.logger = logging.getLogger(f"lco.development-supervisor.{self.state_dir}")
        if not self.logger.handlers:
            handler = RotatingFileHandler(
                self.log_path,
                maxBytes=self.budget.max_log_size_bytes,
                backupCount=3,
                encoding="utf-8",
            )
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            self.logger.addHandler(handler)
            self.logger.setLevel(logging.INFO)

    def _save_state(self, state: SupervisorLoopState) -> None:
        with self._state_lock:
            state.touch()
            try:
                state.last_resource_sample = self._sample_resources(state).as_dict()
                self.state_store.save(state.as_dict())
            except OSError as exc:
                # Persistence failure is safety-critical: do not continue a
                # long-running loop with an ambiguous state.
                state.status = SupervisorLoopStatus.SAFE_ABORT
                state.failure_reason = f"persistenza stato fallita: {exc}"
                self._persistence_failed = True
                self.logger.error(state.failure_reason)

    def _sample_resources(self, state: SupervisorLoopState) -> ResourceSample:
        now = time.monotonic()
        if self._last_resource_sample is not None and now - self._last_resource_sample_time < 1.0:
            return self._last_resource_sample
        pid: int | None = None
        if state.current_run_id:
            path = self._run_json_path(state.current_run_id)
            if path.is_file():
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    pid = int(payload.get("pid")) if payload.get("pid") else None
                except (OSError, ValueError, TypeError, json.JSONDecodeError):
                    pid = None
        sample = self.resource_monitor.sample(
            pid=pid,
            workspace=self.root,
            log_paths=(self.log_path, self.journal_path),
        )
        self.resource_samples.append(sample)
        self._last_resource_sample = sample
        self._last_resource_sample_time = now
        if len(self.resource_samples) > 256:
            del self.resource_samples[:-256]
        return sample

    def _journal(self, event: str, details: dict[str, Any] | None = None) -> None:
        try:
            self.state_store.append_event(event, details)
        except OSError as exc:
            self.logger.error("journal %s fallito: %s", event, exc)

    def load_state(self) -> SupervisorLoopState | None:
        payload = self.state_store.load()
        recovered = False
        reason = ""
        if payload is None:
            recovery = self.state_store.recover()
            payload, recovered, reason = recovery.payload, recovery.recovered, recovery.reason
        if payload is None:
            if reason and (self.state_path.exists() or self.journal_path.exists()):
                self.logger.error("state non leggibile: %s", reason)
            return None
        try:
            state = SupervisorLoopState.from_dict(payload)
        except (TypeError, ValueError) as exc:
            self.logger.error("state non valido: %s", exc)
            return None
        if recovered:
            state.recovery_reason = reason
            self._journal("STATE_RECOVERED", {"reason": reason})
        return state

    def status(self) -> SupervisorLoopState:
        state = self.load_state()
        return state or SupervisorLoopState(str(uuid4()), status=SupervisorLoopStatus.IDLE)

    def close(self) -> None:
        """Release the supervisor log handle after a loop has finished.

        Windows keeps a log file locked while its ``FileHandler`` is alive;
        explicit closure makes short-lived CLI runs and test sandboxes fully
        reclaimable without weakening persistence during execution.
        """
        for handler in list(self.logger.handlers):
            try:
                handler.flush()
                handler.close()
            finally:
                self.logger.removeHandler(handler)

    def __enter__(self) -> "DevelopmentSupervisor":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def request_stop(self) -> SupervisorLoopState:
        self.stop_path.write_text("stop", encoding="utf-8")
        self._stop_event.set()
        state = self.status()
        state.stop_requested = True
        state.status = SupervisorLoopStatus.STOPPED
        state.failure_reason = "STOP richiesto"
        self._journal("STOP_REQUESTED", {"loop_id": state.loop_id})
        self._save_state(state)
        return state

    @staticmethod
    def _pid_alive(pid: int | None) -> bool:
        if pid is None or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except (OSError, ProcessLookupError):
            return False
        return True

    def _run_json_path(self, run_id: str) -> Path:
        """Resolve both the legacy and current runner evidence layouts."""
        current = self.state_dir / "runs" / "codex-runs" / run_id / "run.json"
        legacy = self.state_dir / "runs" / run_id / "run.json"
        return current if current.is_file() or not legacy.is_file() else legacy

    def recover(self) -> SupervisorLoopState:
        state = self.status()
        if state.status is SupervisorLoopStatus.RUNNING_CODEX and state.current_run_id:
            run_path = self._run_json_path(state.current_run_id)
            if run_path.is_file():
                try:
                    run = CodexRun.from_dict(json.loads(run_path.read_text(encoding="utf-8")))
                except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                    state.status = SupervisorLoopStatus.FAILED
                    state.failure_reason = f"run corrotto: {exc}"
                else:
                    if run.status in {CodexRunStatus.RUNNING, CodexRunStatus.STARTING, CodexRunStatus.IDLE_WARNING} and not self._pid_alive(run.pid):
                        run.status = CodexRunStatus.INTERRUPTED
                        run.failure_reason = "PID non più attivo dopo riavvio"
                        run.ended_at = utc_now()
                        run_path.write_text(json.dumps(run.as_dict(), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
                        state.status = SupervisorLoopStatus.FAILED
                        state.failure_reason = "run Codex interrotto: recovery disponibile"
            else:
                state.status = SupervisorLoopStatus.FAILED
                state.failure_reason = "run Codex persistente mancante"
            self._save_state(state)
        return state

    def _new_state(self, prompt: Path, prompt_hash: str, current_version: str, milestone: str) -> SupervisorLoopState:
        state = SupervisorLoopState(
            loop_id=f"loop-{uuid4().hex}",
            current_iteration=0,
            current_version=current_version,
            current_milestone=milestone,
            current_prompt=str(prompt),
            current_prompt_hash=prompt_hash,
            status=SupervisorLoopStatus.READY,
            started_at=utc_now(),
            unattended=self.unattended,
        )
        self._save_state(state)
        return state

    def _budget_exceeded(self, state: SupervisorLoopState) -> bool:
        limit = self.budget.iteration_limit
        if state.current_iteration >= limit:
            state.status = SupervisorLoopStatus.SAFE_ABORT
            state.failure_reason = "budget totale iterazioni esaurito"
            state.budget_counters["iterations"] = state.current_iteration
            return True
        if self._started_monotonic is not None and self.budget.max_total_runtime_seconds is not None:
            if time.monotonic() - self._started_monotonic >= self.budget.max_total_runtime_seconds:
                state.status = SupervisorLoopStatus.SAFE_ABORT
                state.failure_reason = "budget totale runtime esaurito"
                state.budget_counters["runtime_exhausted"] = state.budget_counters.get("runtime_exhausted", 0) + 1
                return True
        return False

    def _resume_metadata(self, state: SupervisorLoopState) -> tuple[str | None, bool]:
        """Return a real session id only for an interrupted Codex run."""
        if not state.current_run_id:
            return None, False
        path = self._run_json_path(state.current_run_id)
        if not path.is_file():
            return None, False
        try:
            run = CodexRun.from_dict(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return None, False
        resumable = run.status in {CodexRunStatus.INTERRUPTED, CodexRunStatus.TIMED_OUT, CodexRunStatus.FAILED}
        return (run.session_id if resumable else None), resumable

    def _should_stop(self, state: SupervisorLoopState) -> bool:
        if self._persistence_failed:
            state.status = SupervisorLoopStatus.SAFE_ABORT
            state.failure_reason = state.failure_reason or "persistenza stato non affidabile"
            return True
        if state.stop_requested or self._stop_event.is_set() or self.stop_path.exists():
            state.stop_requested = True
            state.status = SupervisorLoopStatus.STOPPED
            state.failure_reason = "STOP richiesto"
            self._save_state(state)
            return True
        return False

    def _run_one(self, state: SupervisorLoopState, prompt: Path, prompt_hash: str, *, retry: int = 0, resume_session_id: str | None = None) -> tuple[CodexRun, CollectedResult]:
        state.status = SupervisorLoopStatus.RUNNING_CODEX
        state.current_prompt = str(prompt)
        state.current_prompt_hash = prompt_hash
        state.current_run_id = None
        self._save_state(state)
        collector = ResultCollector(self.root)
        collector.begin()
        run = self.runner.run(
            prompt,
            self.root,
            supervisor_iteration=state.current_iteration,
            supervisor_loop_id=state.loop_id,
            stop_event=self._stop_event,
            resume_session_id=resume_session_id,
            retry_count=retry,
            resume_count=state.resume_count,
        )
        state.current_run_id = run.codex_run_id
        state.prompt_runs[prompt_hash] = run.codex_run_id
        self._save_state(state)
        state.status = SupervisorLoopStatus.ANALYZING_RESULT
        self._save_state(state)
        result = collector.collect(run)
        run.report_paths = result.report_paths
        run.artifact_paths = result.artifact_paths
        run.result_summary = result.summary or run.result_summary
        run_path = self._run_json_path(run.codex_run_id)
        if run_path.is_file():
            run_path.write_text(json.dumps(run.as_dict(), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return run, result

    def _recover_failed(self, state: SupervisorLoopState, prompt: Path, prompt_hash: str, run: CodexRun) -> tuple[CodexRun, CollectedResult] | None:
        state.iteration_failures += 1
        state.budget_counters["failures"] = state.iteration_failures
        if state.iteration_failures > self.budget.failure_limit:
            state.status = SupervisorLoopStatus.FAILED
            state.failure_reason = "budget errori iterazione esaurito"
            self._journal("BUDGET_EXHAUSTED", {"kind": "failures", "iteration": state.current_iteration})
            self._save_state(state)
            return None
        state.retries += 1
        resume_supported = bool(getattr(getattr(self.runner, "config", None), "persist_session", False))
        if run.session_id and resume_supported and state.resume_count < self.budget.max_resume_attempts:
            state.resume_count += 1
            state.status = SupervisorLoopStatus.RUNNING_CODEX
            self._journal("CODEX_RESUME_REQUESTED", {"run_id": run.codex_run_id, "session_id": run.session_id})
            self._save_state(state)
            try:
                return self._run_one(state, prompt, prompt_hash, retry=state.retries, resume_session_id=run.session_id)
            except Exception as exc:
                self.logger.warning("resume fallito: %s", exc)
        if state.restart_count >= self.budget.max_codex_restarts:
            state.status = SupervisorLoopStatus.FAILED
            state.failure_reason = "budget restart Codex esaurito"
            self._save_state(state)
            return None
        state.restart_count += 1
        state.status = SupervisorLoopStatus.RUNNING_CODEX
        state.budget_counters["restarts"] = state.restart_count
        self._journal("CODEX_RESTART_REQUESTED", {"run_id": run.codex_run_id, "reason": run.failure_reason})
        self._save_state(state)
        time.sleep(self.budget.exponential_backoff_seconds * (2 ** max(0, state.restart_count - 1)))
        return self._run_one(state, prompt, prompt_hash, retry=state.retries)

    def start(
        self,
        prompt_file: str | Path,
        *,
        current_version: str = "",
        milestone: str = "",
        max_iterations: int | None = None,
        resume_existing: bool = False,
    ) -> SupervisorLoopState:
        prompt = Path(prompt_file).expanduser().resolve()
        discovery = PromptDiscovery((self.root, prompt.parent, self.state_dir))
        if not prompt.is_file():
            raise PromptDiscoveryError(f"prompt iniziale non trovato: {prompt}")
        prompt_hash = hash_file(prompt)
        state = self.load_state()
        resume_session_id: str | None = None
        resume_current_iteration = False
        if resume_existing and state is not None:
            if state.status in {SupervisorLoopStatus.FAILED, SupervisorLoopStatus.SAFE_ABORT, SupervisorLoopStatus.WAITING_DECISION}:
                resume_session_id, resume_current_iteration = self._resume_metadata(state)
                if not resume_current_iteration:
                    # A failed run without a recoverable session is restarted
                    # from the same prompt, never silently advanced.
                    resume_current_iteration = state.current_iteration > 0 and bool(state.current_prompt)
                if state.current_prompt and Path(state.current_prompt).is_file():
                    prompt = Path(state.current_prompt).resolve()
                    prompt_hash = hash_file(prompt)
                state.status = SupervisorLoopStatus.READY
                state.stop_requested = False
                state.recovery_reason = "resume/restart richiesto dopo riavvio"
                self._journal("SUPERVISOR_RECOVERY_STARTED", {"resume": bool(resume_session_id), "restart": not bool(resume_session_id)})
                self._save_state(state)
            else:
                state = None
        if state is None or state.status in {SupervisorLoopStatus.COMPLETE, SupervisorLoopStatus.STOPPED, SupervisorLoopStatus.FAILED, SupervisorLoopStatus.SAFE_ABORT, SupervisorLoopStatus.WAITING_USER}:
            state = self._new_state(prompt, prompt_hash, current_version, milestone)
        elif discovery.duplicate(prompt_hash, state.completed_prompt_hashes):
            state.status = SupervisorLoopStatus.SAFE_ABORT
            state.failure_reason = "prompt già completato"
            self._save_state(state)
            return state
        # A pre-existing external stop signal is authoritative.  Older a37
        # behaviour removed it during startup, which could race a service
        # manager and launch a new Codex run after the operator had requested
        # STOP.  A deliberate new run can clear the file explicitly through
        # the CLI recovery command.
        if self.stop_path.exists():
            state.stop_requested = True
            state.status = SupervisorLoopStatus.STOPPED
            state.failure_reason = "STOP richiesto da file esterno prima dell'avvio"
            self._journal("EXTERNAL_STOP_DETECTED", {"path": str(self.stop_path)})
            self._save_state(state)
            return state
        self._stop_event.clear()
        limit = max_iterations or self.budget.iteration_limit
        if limit < 1:
            raise ValueError("max_iterations deve essere positivo")
        self._started_monotonic = time.monotonic()
        while state.current_iteration < limit:
            if self._should_stop(state):
                return state
            if (state.current_iteration and isinstance(self.runner, NonInteractiveCodexRunner)
                    and os.getenv("LCO_DIAL_BACKOFF", "1") != "0"):
                from lco.monitoring.dial import resource_delay
                resource_delay(self._stop_event)
            if self._should_stop(state):
                return state
            if self._budget_exceeded(state):
                self._save_state(state)
                self._journal("BUDGET_EXHAUSTED", {"kind": "iterations_or_runtime"})
                return state
            if discovery.duplicate(prompt_hash, state.completed_prompt_hashes):
                state.status = SupervisorLoopStatus.FAILED
                state.failure_reason = "prompt duplicato bloccato"
                self._save_state(state)
                return state
            if resume_current_iteration:
                resume_current_iteration = False
            else:
                state.current_iteration += 1
            try:
                run, collected = self._run_one(state, prompt, prompt_hash, resume_session_id=resume_session_id)
                resume_session_id = None
            except Exception as exc:
                state.status = SupervisorLoopStatus.FAILED
                state.failure_reason = f"runner error: {type(exc).__name__}: {exc}"
                self._save_state(state)
                return state
            # A stop request is authoritative for the whole supervisor loop.  A
            # runner may return immediately after the request, so normalize the
            # persisted loop state before result collection/decision handling;
            # otherwise a late STOPPED run could be misclassified as a missing
            # decision and overwrite STOPPED with WAITING_DECISION.
            if run.status is CodexRunStatus.STOPPED or state.stop_requested or self._stop_event.is_set():
                state.status = SupervisorLoopStatus.STOPPED
                state.stop_requested = True
                state.failure_reason = run.failure_reason or "loop arrestato dall'utente"
                self._save_state(state)
                return state
            if run.status is CodexRunStatus.WAITING_USER or collected.human_action_required:
                state.status = SupervisorLoopStatus.WAITING_USER
                state.human_gate = collected.summary or run.failure_reason
                self._save_state(state)
                return state
            if run.status in {CodexRunStatus.FAILED, CodexRunStatus.TIMED_OUT, CodexRunStatus.INTERRUPTED, CodexRunStatus.SAFE_ABORT}:
                recovered = self._recover_failed(state, prompt, prompt_hash, run)
                if recovered is None:
                    return state
                run, collected = recovered
                if run.status in {CodexRunStatus.FAILED, CodexRunStatus.TIMED_OUT, CodexRunStatus.INTERRUPTED, CodexRunStatus.SAFE_ABORT}:
                    state.status = SupervisorLoopStatus.FAILED
                    state.failure_reason = run.failure_reason or "Codex run fallito dopo recovery"
                    self._save_state(state)
                    return state
            if collected.status != "PASS" or collected.decision is None:
                state.status = SupervisorLoopStatus.WAITING_DECISION
                state.last_report = collected.report_paths[-1] if collected.report_paths else None
                state.failure_reason = "decision o report verificabile mancante"
                self._save_state(state)
                return state
            decision = collected.decision
            if decision.iteration != state.current_iteration:
                state.status = SupervisorLoopStatus.WAITING_DECISION
                state.failure_reason = "iteration decisione non coerente"
                self._save_state(state)
                return state
            state.decision = decision.decision
            state.current_version = decision.next_version or state.current_version
            state.current_milestone = decision.next_milestone
            state.last_report = collected.report_paths[-1] if collected.report_paths else None
            state.completed_prompt_hashes = tuple(dict.fromkeys((*state.completed_prompt_hashes, prompt_hash)))
            state.iteration_failures = 0
            if decision.blocking_issues:
                state.status = SupervisorLoopStatus.WAITING_USER
                state.failure_reason = "; ".join(decision.blocking_issues)
                self._save_state(state)
                return state
            if decision.decision is SupervisorDecisionType.STOP:
                state.status = SupervisorLoopStatus.COMPLETE
                state.next_prompt = None
                self._save_state(state)
                return state
            state.status = {
                SupervisorDecisionType.FIX: SupervisorLoopStatus.FIXING,
                SupervisorDecisionType.HARDEN: SupervisorLoopStatus.HARDENING,
                SupervisorDecisionType.ADVANCE: SupervisorLoopStatus.ADVANCING,
            }[decision.decision]
            try:
                prompt, prompt_hash = discovery.resolve(decision, prompt)
            except PromptDiscoveryError as exc:
                state.status = SupervisorLoopStatus.WAITING_USER
                state.failure_reason = str(exc)
                self._save_state(state)
                return state
            if discovery.duplicate(prompt_hash, state.completed_prompt_hashes):
                state.status = SupervisorLoopStatus.SAFE_ABORT
                state.failure_reason = "next prompt già completato"
                self._save_state(state)
                return state
            state.next_prompt = str(prompt)
            self._save_state(state)
        state.status = SupervisorLoopStatus.SAFE_ABORT
        state.failure_reason = "budget iterazioni esaurito"
        self._save_state(state)
        return state

    def watch_payload(self) -> dict[str, object]:
        state = self.status()
        run_payload: dict[str, object] = {}
        if state.current_run_id:
            path = self._run_json_path(state.current_run_id)
            if path.is_file():
                try:
                    run_payload = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    run_payload = {"status": "CORRUPT"}
        return {
            "loop": state.as_dict(),
            "run": run_payload,
            "log": str(self.log_path),
            "state": str(self.state_path),
            "journal": str(self.journal_path),
            "unattended": self.unattended,
            "resource_trend": self.resource_monitor.trend(self.resource_samples),
        }

    def write_summary(self, state: SupervisorLoopState | None = None) -> tuple[Path, Path]:
        current = state or self.status()
        return write_session_summary(
            current,
            state_dir=self.state_dir,
            resource_trend=self.resource_monitor.trend(self.resource_samples),
        )
