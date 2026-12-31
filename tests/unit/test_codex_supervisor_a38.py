from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from lco.supervision import (
    AtomicStateStore,
    CodexCommandBuilder,
    CodexRun,
    CodexRunStatus,
    CodexCliInfo,
    DevelopmentSupervisor,
    ResourceMonitor,
    SupervisorBudget,
    SupervisorLoopStatus,
    hash_file,
    utc_now,
)


def _decision(iteration: int, kind: str, prompt: str | None) -> dict[str, object]:
    return {
        "iteration": iteration,
        "current_version": "0.1.0a38",
        "decision": kind,
        "next_version": "0.1.0a38",
        "next_milestone": f"M{iteration}",
        "reasons": ["evidence"],
        "blocking_issues": [],
        "required_tests": ["stress"],
        "prompt_file": prompt,
    }


class _StressRunner:
    def __init__(self, fail_iteration: int | None = None) -> None:
        self.calls = 0
        self.fail_iteration = fail_iteration

    def run(self, prompt_file: Path, workspace: Path, *, supervisor_iteration: int, supervisor_loop_id: str, **_: object) -> CodexRun:
        self.calls += 1
        now = utc_now()
        if self.fail_iteration == supervisor_iteration and self.calls == supervisor_iteration:
            return CodexRun(
                f"failed-{self.calls}", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace),
                status=CodexRunStatus.FAILED, started_at=now, ended_at=now, failure_reason="injected tool failure",
            )
        report = workspace / f"iteration-{supervisor_iteration}-report.json"
        report.write_text(json.dumps({"status": "PASS", "tests": {"passed": 1, "failed": 0}}), encoding="utf-8")
        next_prompt: str | None = None
        decision = "STOP"
        if supervisor_iteration < 10:
            next_path = workspace / f"prompt-{supervisor_iteration + 1}.txt"
            next_path.write_text(f"iteration {supervisor_iteration + 1}", encoding="utf-8")
            next_prompt = next_path.name
            decision = "FIX" if supervisor_iteration % 3 == 1 else ("HARDEN" if supervisor_iteration % 3 == 2 else "ADVANCE")
        (workspace / "decision.json").write_text(json.dumps(_decision(supervisor_iteration, decision, next_prompt)), encoding="utf-8")
        return CodexRun(
            f"run-{self.calls}", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace),
            status=CodexRunStatus.COMPLETED, started_at=now, ended_at=now, result_summary="verified",
        )


def test_atomic_state_checksum_and_journal_recovery(tmp_path: Path) -> None:
    store = AtomicStateStore(tmp_path / "state.json")
    payload = {"status": "RUNNING", "iteration": 3}
    digest = store.save(payload)
    assert len(digest) == 64
    assert store.load() == payload
    (tmp_path / "state.json").write_text("{corrupt", encoding="utf-8")
    recovered = store.recover()
    assert recovered.recovered
    assert recovered.payload == payload
    assert store.load() == payload


def test_corrupt_journal_does_not_create_ambiguous_state(tmp_path: Path) -> None:
    store = AtomicStateStore(tmp_path / "state.json")
    store.journal_path.write_text("not-json\n", encoding="utf-8")
    result = store.recover()
    assert result.payload is None
    assert "nessun record" in result.reason


def test_ten_iteration_stress_persists_resources_and_summary(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt-1.txt"
    prompt.write_text("iteration 1", encoding="utf-8")
    runner = _StressRunner()
    supervisor = DevelopmentSupervisor(
        tmp_path,
        state_dir=tmp_path / "state",
        runner=runner,
        unattended=True,
        budget=SupervisorBudget(
            max_iterations=10,
            max_total_iterations=10,
            idle_warning_seconds=1,
            idle_timeout_seconds=2,
            hard_timeout_seconds=3,
            poll_interval_seconds=0.01,
        ),
    )
    state = supervisor.start(prompt, current_version="0.1.0a38", milestone="STRESS")
    assert state.status is SupervisorLoopStatus.COMPLETE
    assert state.current_iteration == 10
    assert state.unattended
    assert runner.calls == 10
    assert (tmp_path / "state" / "loop-state.journal.jsonl").is_file()
    summary_md, summary_json = supervisor.write_summary(state)
    assert summary_md.is_file() and summary_json.is_file()
    assert json.loads(summary_json.read_text(encoding="utf-8"))["surf_writes"] == 0
    supervisor.close()


def test_failure_budget_stops_after_bounded_recovery(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("fail", encoding="utf-8")
    runner = _StressRunner(fail_iteration=1)
    supervisor = DevelopmentSupervisor(
        tmp_path,
        state_dir=tmp_path / "state",
        runner=runner,
        budget=SupervisorBudget(
            max_iterations=2,
            max_codex_restarts=0,
            max_iteration_failures=0,
            idle_warning_seconds=1,
            idle_timeout_seconds=2,
            hard_timeout_seconds=3,
        ),
    )
    state = supervisor.start(prompt)
    assert state.status is SupervisorLoopStatus.FAILED
    assert state.budget_counters["failures"] == 1
    supervisor.close()


def test_external_stop_file_is_authoritative(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("stop", encoding="utf-8")

    class Slow:
        def run(self, prompt_file: Path, workspace: Path, *, supervisor_iteration: int, supervisor_loop_id: str, stop_event: threading.Event | None = None, **_: object) -> CodexRun:
            while stop_event is not None and not stop_event.is_set():
                time.sleep(0.01)
            now = utc_now()
            return CodexRun("slow", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace), status=CodexRunStatus.STOPPED, started_at=now, ended_at=now)

    stop_file = tmp_path / "external.stop"
    supervisor = DevelopmentSupervisor(
        tmp_path,
        state_dir=tmp_path / "state",
        stop_path=stop_file,
        runner=Slow(),
        budget=SupervisorBudget(max_iterations=1, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3),
    )
    result: list[object] = []
    thread = threading.Thread(target=lambda: result.append(supervisor.start(prompt)), daemon=True)
    thread.start()
    time.sleep(0.05)
    stop_file.write_text("stop", encoding="utf-8")
    supervisor._stop_event.set()
    thread.join(timeout=3)
    assert not thread.is_alive()
    assert result and result[0].status is SupervisorLoopStatus.STOPPED
    supervisor.close()


def test_persisted_resume_command_does_not_use_ephemeral() -> None:
    info = CodexCliInfo("codex.cmd", "0.144.6", "READY", True, True, True, "")
    command = CodexCommandBuilder(info).build(Path.cwd(), Path.cwd() / "out.txt", persist_session=True)
    assert "--ephemeral" not in command


def test_resource_monitor_trend_is_repeatable(tmp_path: Path) -> None:
    monitor = ResourceMonitor()
    first = monitor.sample(pid=None, workspace=tmp_path)
    (tmp_path / "evidence.log").write_text("x" * 10, encoding="utf-8")
    second = monitor.sample(pid=None, workspace=tmp_path)
    trend = monitor.trend([first, second])
    assert trend["samples"] == 2
    assert trend["workspace_growth_bytes"] >= 10


def test_real_resume_metadata_path_is_used_when_runner_supports_it(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("resume", encoding="utf-8")

    class ResumeRunner(_StressRunner):
        config = type("Config", (), {"persist_session": True})()

        def __init__(self) -> None:
            super().__init__()
            self.resume_ids: list[str | None] = []

        def run(self, prompt_file: Path, workspace: Path, *, supervisor_iteration: int, supervisor_loop_id: str, resume_session_id: str | None = None, **kwargs: object) -> CodexRun:
            self.resume_ids.append(resume_session_id)
            self.calls += 1
            now = utc_now()
            if self.calls == 1:
                return CodexRun(
                    "interrupted", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace),
                    status=CodexRunStatus.FAILED, session_id="real-session-1", started_at=now, ended_at=now,
                    failure_reason="controlled crash",
                )
            report = workspace / "resume-report.json"
            report.write_text(json.dumps({"status": "PASS", "tests": {"passed": 1, "failed": 0}}), encoding="utf-8")
            (workspace / "decision.json").write_text(json.dumps(_decision(1, "STOP", None)), encoding="utf-8")
            return CodexRun(
                "resumed", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace),
                status=CodexRunStatus.COMPLETED, session_id="real-session-1", started_at=now, ended_at=now,
            )

    runner = ResumeRunner()
    supervisor = DevelopmentSupervisor(
        tmp_path,
        state_dir=tmp_path / "state",
        runner=runner,
        budget=SupervisorBudget(max_iterations=2, max_resume_attempts=1, max_codex_restarts=0, max_iteration_failures=1, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3),
    )
    state = supervisor.start(prompt)
    assert state.status is SupervisorLoopStatus.COMPLETE
    assert runner.resume_ids == [None, "real-session-1"]
    assert state.resume_count == 1
    supervisor.close()


def test_log_rotation_preserves_recent_audit(tmp_path: Path) -> None:
    supervisor = DevelopmentSupervisor(
        tmp_path,
        state_dir=tmp_path / "state",
        budget=SupervisorBudget(max_log_size_bytes=256, max_iterations=1, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3),
    )
    for index in range(40):
        supervisor.logger.info("audit event %s %s", index, "x" * 80)
    supervisor.close()
    rotated = list((tmp_path / "state").glob("development-supervisor.log.*"))
    assert rotated
