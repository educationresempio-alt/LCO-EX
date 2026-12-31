"""Non-interactive Codex process runner with bounded monitoring."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .cli import CodexCliResolver, CodexCommandBuilder
from .models import CodexRun, CodexRunStatus, SupervisorBudget, hash_file, utc_now


@dataclass(frozen=True)
class CodexRunnerConfig:
    budget: SupervisorBudget = SupervisorBudget()
    sandbox: str = "workspace-write"
    model: str | None = None
    persist_session: bool = False

    def validate(self) -> "CodexRunnerConfig":
        self.budget.validate()
        if self.sandbox not in {"read-only", "workspace-write"}:
            raise ValueError("invalid Codex sandbox")
        return self


class NonInteractiveCodexRunner:
    """Run one prompt and preserve enough evidence for recovery/audit.

    The runner intentionally owns one child process only.  A supervisor loop
    creates a new runner invocation for each iteration rather than keeping a
    resident Codex session alive indefinitely.
    """

    def __init__(
        self,
        state_dir: str | Path,
        resolver: CodexCliResolver | None = None,
        config: CodexRunnerConfig | None = None,
    ) -> None:
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.resolver = resolver or CodexCliResolver()
        self.config = (config or CodexRunnerConfig()).validate()

    @staticmethod
    def process_alive(pid: int | None) -> bool:
        if pid is None or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except (OSError, ProcessLookupError):
            return False
        return True

    @staticmethod
    def terminate_process_tree(pid: int | None) -> None:
        if pid is None or pid <= 0:
            return
        if os.name == "nt":
            subprocess.run(["taskkill.exe", "/PID", str(pid), "/T", "/F"], capture_output=True, text=True, check=False)
        else:
            try:
                os.kill(pid, 15)
            except OSError:
                return

    def _persist(self, run: CodexRun, path: Path) -> None:
        path.write_text(json.dumps(run.as_dict(), ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    def _append_event(self, events_path: Path, payload: dict[str, object]) -> None:
        with events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")

    def run(
        self,
        prompt_file: str | Path,
        workspace: str | Path,
        *,
        supervisor_iteration: int,
        supervisor_loop_id: str,
        stop_event: threading.Event | None = None,
        resume_session_id: str | None = None,
        retry_count: int = 0,
        resume_count: int = 0,
    ) -> CodexRun:
        prompt = Path(prompt_file).expanduser().resolve()
        workdir = Path(workspace).expanduser().resolve()
        if not prompt.is_file() or prompt.suffix.casefold() not in {".txt", ".md"}:
            raise ValueError(f"prompt non valido: {prompt}")
        if not workdir.is_dir():
            raise ValueError(f"workspace non valido: {workdir}")
        info = self.resolver.discover()
        if info.status == "ERROR" or not info.path:
            run = CodexRun(str(uuid4()), supervisor_iteration, str(prompt), hash_file(prompt), str(workdir), status=CodexRunStatus.SAFE_ABORT, retry_count=retry_count, resume_count=resume_count, failure_reason=info.reason, created_at=utc_now())
            run_dir = self.state_dir / "codex-runs" / run.codex_run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            self._persist(run, run_dir / "run.json")
            return run
        run_id = str(uuid4())
        run_dir = self.state_dir / "codex-runs" / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = run_dir / "stdout.log"
        stderr_path = run_dir / "stderr.log"
        events_path = run_dir / "events.jsonl"
        output_path = run_dir / "last-message.txt"
        builder = CodexCommandBuilder(info, sandbox=self.config.sandbox, model=self.config.model)
        command = builder.build(
            workdir,
            output_path,
            resume_session_id=resume_session_id,
            persist_session=self.config.persist_session,
        )
        now = utc_now()
        run = CodexRun(
            codex_run_id=run_id,
            supervisor_iteration=supervisor_iteration,
            prompt_file=str(prompt),
            prompt_hash=hash_file(prompt),
            workspace=str(workdir),
            command=command,
            started_at=now,
            last_heartbeat=now,
            pid=None,
            status=CodexRunStatus.STARTING,
            stdout_path=str(stdout_path),
            stderr_path=str(stderr_path),
            events_path=str(events_path),
            retry_count=retry_count,
            resume_count=resume_count,
            timeout=self.config.budget.hard_timeout_seconds,
            idle_timeout=self.config.budget.idle_timeout_seconds,
            created_at=now,
        )
        run_json = run_dir / "run.json"
        self._persist(run, run_json)
        try:
            process = subprocess.Popen(
                list(command),
                cwd=str(workdir),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            run.status = CodexRunStatus.FAILED
            run.failure_reason = f"avvio Codex fallito: {exc}"
            run.ended_at = utc_now()
            self._persist(run, run_json)
            return run
        run.pid = process.pid
        run.status = CodexRunStatus.RUNNING
        self._persist(run, run_json)
        event_queue: queue.Queue[tuple[str, str, float]] = queue.Queue()
        reader_errors: list[str] = []

        def consume(stream: object, path: Path, name: str) -> None:
            try:
                assert hasattr(stream, "readline")
                with path.open("w", encoding="utf-8", errors="replace") as output:
                    for line in iter(stream.readline, ""):  # type: ignore[attr-defined]
                        output.write(line)
                        output.flush()
                        event_queue.put((name, line, time.monotonic()))
            except Exception as exc:  # pragma: no cover - defensive thread boundary
                reader_errors.append(f"{name}: {type(exc).__name__}: {exc}")

        threads = [
            threading.Thread(target=consume, args=(process.stdout, stdout_path, "stdout"), daemon=True),
            threading.Thread(target=consume, args=(process.stderr, stderr_path, "stderr"), daemon=True),
        ]
        for thread in threads:
            thread.start()
        try:
            if process.stdin is not None:
                process.stdin.write(prompt.read_text(encoding="utf-8"))
                process.stdin.close()
        except (OSError, ValueError) as exc:
            run.failure_reason = f"invio prompt fallito: {exc}"
            self.terminate_process_tree(process.pid)
        started = time.monotonic()
        last_activity = started
        human_gate_seen = False
        idle_warning = False
        stop_requested = False
        while True:
            while True:
                try:
                    stream_name, line, event_time = event_queue.get_nowait()
                except queue.Empty:
                    break
                last_activity = event_time
                run.last_heartbeat = utc_now()
                run.last_output = line.strip()[-500:]
                upper = line.upper()
                if any(marker in upper for marker in ("HUMAN_ACTION_REQUIRED", "WAITING_USER", "APPROVAL_REQUIRED", "REAL_ACTION")):
                    human_gate_seen = True
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict):
                        thread_id = parsed.get("thread_id") or parsed.get("session_id")
                        if isinstance(thread_id, str) and thread_id:
                            run.session_id = thread_id
                        self._append_event(events_path, {"at": utc_now(), "stream": stream_name, "event": parsed})
                    else:
                        self._append_event(events_path, {"at": utc_now(), "stream": stream_name, "text": line.rstrip()})
                except json.JSONDecodeError:
                    self._append_event(events_path, {"at": utc_now(), "stream": stream_name, "text": line.rstrip()})
                self._persist(run, run_json)
            if stop_event is not None and stop_event.is_set():
                stop_requested = True
                self.terminate_process_tree(process.pid)
            elapsed = time.monotonic() - started
            idle = time.monotonic() - last_activity
            if not idle_warning and idle >= self.config.budget.idle_warning_seconds:
                idle_warning = True
                run.status = CodexRunStatus.IDLE_WARNING
                self._append_event(events_path, {"at": utc_now(), "event": "IDLE_WARNING", "idle_seconds": round(idle, 3)})
                self._persist(run, run_json)
            if idle >= self.config.budget.idle_timeout_seconds and process.poll() is None:
                self.terminate_process_tree(process.pid)
                run.status = CodexRunStatus.TIMED_OUT
                run.failure_reason = "idle timeout Codex"
            if elapsed >= self.config.budget.hard_timeout_seconds and process.poll() is None:
                self.terminate_process_tree(process.pid)
                run.status = CodexRunStatus.TIMED_OUT
                run.failure_reason = "hard timeout Codex"
            if process.poll() is not None:
                break
            time.sleep(self.config.budget.poll_interval_seconds)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.terminate_process_tree(process.pid)
        for thread in threads:
            thread.join(timeout=5)
        run.exit_code = process.returncode
        if stop_requested:
            run.status = CodexRunStatus.STOPPED
            run.failure_reason = "STOP richiesto dal supervisore"
        elif human_gate_seen:
            run.status = CodexRunStatus.WAITING_USER
            run.failure_reason = "Codex ha richiesto un intervento umano"
        elif run.status not in {CodexRunStatus.TIMED_OUT, CodexRunStatus.FAILED}:
            run.status = CodexRunStatus.COMPLETED if process.returncode == 0 else CodexRunStatus.FAILED
        if reader_errors and not run.failure_reason:
            run.failure_reason = "; ".join(reader_errors)
            run.status = CodexRunStatus.FAILED
        if output_path.exists():
            run.result_summary = output_path.read_text(encoding="utf-8", errors="replace")[:2000]
        elif stdout_path.exists():
            run.result_summary = stdout_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        if run.status is CodexRunStatus.FAILED and stderr_path.exists() and not run.failure_reason:
            run.failure_reason = stderr_path.read_text(encoding="utf-8", errors="replace")[-1000:]
        run.last_heartbeat = utc_now()
        run.ended_at = utc_now()
        self._persist(run, run_json)
        return run
