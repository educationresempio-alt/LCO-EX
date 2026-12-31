from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from lco.supervision import (
    CodexCliResolver,
    CodexCommandBuilder,
    CodexRun,
    CodexRunStatus,
    CodexRunnerConfig,
    DecisionAdapter,
    DecisionParseError,
    DevelopmentSupervisor,
    NonInteractiveCodexRunner,
    PromptDiscovery,
    PromptDiscoveryError,
    SupervisorBudget,
    SupervisorDecisionType,
    SupervisorLoopStatus,
    hash_file,
)


def _decision(iteration: int, decision: str, next_prompt: str | None) -> dict[str, object]:
    return {
        "iteration": iteration,
        "current_version": "0.1.0a37",
        "decision": decision,
        "next_version": "0.1.0a37",
        "next_milestone": f"M{iteration}",
        "reasons": ["evidence verified"],
        "blocking_issues": [],
        "required_tests": ["unit"],
        "prompt_file": next_prompt,
    }


class _FakeRunner:
    def __init__(self, fail_first: bool = False) -> None:
        self.calls = 0
        self.fail_first = fail_first

    def run(self, prompt_file: Path, workspace: Path, *, supervisor_iteration: int, supervisor_loop_id: str, **_: object) -> CodexRun:
        self.calls += 1
        run_id = f"fake-{self.calls}"
        now = "2026-08-11T00:00:00+00:00"
        if self.fail_first and self.calls == 1:
            return CodexRun(run_id, supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace), status=CodexRunStatus.FAILED, started_at=now, last_heartbeat=now, ended_at=now, failure_reason="injected crash")
        report = workspace / f"iteration-{supervisor_iteration}-report.json"
        report.write_text(json.dumps({"status": "PASS", "tests": {"passed": 1, "failed": 0}}), encoding="utf-8")
        if supervisor_iteration < 3:
            next_prompt = workspace / f"prompt-{supervisor_iteration + 1}.txt"
            next_prompt.write_text(f"iteration {supervisor_iteration + 1}", encoding="utf-8")
            decision = "FIX" if supervisor_iteration == 1 else "ADVANCE"
            prompt_name: str | None = next_prompt.name
        else:
            decision = "STOP"
            prompt_name = None
        (workspace / "decision.json").write_text(json.dumps(_decision(supervisor_iteration, decision, prompt_name)), encoding="utf-8")
        return CodexRun(run_id, supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace), status=CodexRunStatus.COMPLETED, started_at=now, last_heartbeat=now, ended_at=now, result_summary="verified")


def test_codex_discovery_and_command_builder() -> None:
    info = CodexCliResolver().discover()
    assert info.status == "READY"
    assert info.noninteractive and info.json_events
    assert info.resume_supported
    with TemporaryDirectory() as directory:
        command = CodexCommandBuilder(info).build(directory, Path(directory) / "logs" / "last.txt")
    assert "--json" in command
    assert "--sandbox" in command
    assert "-" == command[-1]
    assert all(";" not in item and "|" not in item for item in command)


def test_missing_codex_cli_is_classified_as_error(tmp_path: Path, monkeypatch: object) -> None:
    # Remove the normal user launcher/PATH fallback so the explicit missing
    # executable exercises the resolver's ERROR branch.
    monkeypatch.setenv("APPDATA", str(tmp_path / "no-appdata"))  # type: ignore[attr-defined]
    monkeypatch.setenv("PATH", str(tmp_path))  # type: ignore[attr-defined]
    info = CodexCliResolver(tmp_path / "missing-codex.cmd").discover()
    assert info.status == "ERROR"
    assert not info.noninteractive


def test_malformed_decision_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "decision.json"
    path.write_text("{\"iteration\": 1, \"decision\": \"ADVANCE\"}", encoding="utf-8")
    try:
        DecisionAdapter().parse_file(path)
    except DecisionParseError as exc:
        assert "missing fields" in str(exc)
    else:
        raise AssertionError("malformed decision was accepted")


def test_models_are_persistent_and_prompt_hash_is_deterministic(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("hello", encoding="utf-8")
    run = CodexRun("r1", 1, str(prompt), hash_file(prompt), str(tmp_path), status=CodexRunStatus.COMPLETED)
    restored = CodexRun.from_dict(run.as_dict())
    assert restored.canonical_json() == run.canonical_json()
    assert PromptDiscovery.duplicate(hash_file(prompt), (hash_file(prompt),))


def test_prompt_discovery_rejects_external_next_prompt(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("x", encoding="utf-8")
    external = tmp_path.parent / "outside.txt"
    external.write_text("no", encoding="utf-8")
    decision = _decision(1, "FIX", str(external))
    from lco.supervision import SupervisorDecision
    parsed = SupervisorDecision.from_dict(decision)
    try:
        PromptDiscovery((tmp_path,)).resolve(parsed, prompt)
    except PromptDiscoveryError:
        pass
    else:
        raise AssertionError("external prompt was accepted")


def test_three_iteration_supervisor_loop_persists_decisions(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt-1.txt"
    prompt.write_text("iteration 1", encoding="utf-8")
    runner = _FakeRunner()
    supervisor = DevelopmentSupervisor(tmp_path, state_dir=tmp_path / "state", runner=runner, budget=SupervisorBudget(max_iterations=3, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3))
    state = supervisor.start(prompt, current_version="0.1.0a37", milestone="M0")
    assert state.status is SupervisorLoopStatus.COMPLETE
    assert state.current_iteration == 3
    assert state.decision is SupervisorDecisionType.STOP
    assert runner.calls == 3
    assert (tmp_path / "state" / "loop-state.json").is_file()


def test_supervisor_retries_failed_run_with_budget(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("retry", encoding="utf-8")
    runner = _FakeRunner(fail_first=True)
    supervisor = DevelopmentSupervisor(tmp_path, state_dir=tmp_path / "state", runner=runner, budget=SupervisorBudget(max_codex_restarts=1, max_iteration_failures=1, max_iterations=3, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3, exponential_backoff_seconds=0.01))
    state = supervisor.start(prompt)
    assert state.status is SupervisorLoopStatus.COMPLETE
    assert state.restart_count == 1
    assert runner.calls >= 2


def test_missing_decision_is_not_implicit_advance(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("no decision", encoding="utf-8")

    class NoDecision(_FakeRunner):
        def run(self, prompt_file: Path, workspace: Path, *, supervisor_iteration: int, supervisor_loop_id: str, **kwargs: object) -> CodexRun:
            self.calls += 1
            report = workspace / "report.json"
            report.write_text(json.dumps({"status": "PASS"}), encoding="utf-8")
            now = "2026-08-11T00:00:00+00:00"
            return CodexRun("no-decision", supervisor_iteration, str(prompt_file), hash_file(prompt_file), str(workspace), status=CodexRunStatus.COMPLETED, started_at=now, last_heartbeat=now, ended_at=now)

    state = DevelopmentSupervisor(tmp_path, state_dir=tmp_path / "state", runner=NoDecision(), budget=SupervisorBudget(max_iterations=1, idle_warning_seconds=1, idle_timeout_seconds=2, hard_timeout_seconds=3)).start(prompt)
    assert state.status is SupervisorLoopStatus.WAITING_DECISION
    assert state.decision is None


def test_recovery_marks_stale_pid(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("recover", encoding="utf-8")
    supervisor = DevelopmentSupervisor(tmp_path, state_dir=tmp_path / "state", runner=_FakeRunner())
    state = supervisor._new_state(prompt, hash_file(prompt), "0.1.0a37", "M")
    state.status = SupervisorLoopStatus.RUNNING_CODEX
    state.current_run_id = "stale"
    supervisor._save_state(state)
    run_dir = tmp_path / "state" / "runs" / "stale"
    run_dir.mkdir(parents=True)
    run = CodexRun("stale", 1, str(prompt), hash_file(prompt), str(tmp_path), status=CodexRunStatus.RUNNING, pid=999999, started_at="2026-08-11T00:00:00+00:00")
    (run_dir / "run.json").write_text(json.dumps(run.as_dict()), encoding="utf-8")
    recovered = supervisor.recover()
    assert recovered.status is SupervisorLoopStatus.FAILED
    assert "interrotto" in recovered.failure_reason


def test_runner_enforces_idle_timeout_and_cleans_child(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("idle timeout", encoding="utf-8")
    fake = tmp_path / "fake-codex.cmd"
    fake.write_text(
        "@echo off\n"
        "if \"%1\"==\"--version\" echo codex-cli 0.0.0 & exit /b 0\n"
        "if \"%1\"==\"exec\" if \"%2\"==\"--help\" (echo Run Codex non-interactively & echo --json & exit /b 0)\n"
        "if \"%1\"==\"exec\" if \"%2\"==\"resume\" if \"%3\"==\"--help\" (echo Resume a previous session & exit /b 0)\n"
        "if \"%1\"==\"exec\" (echo {\"type\":\"thread.started\",\"thread_id\":\"fake\"} & powershell -NoProfile -Command \"Start-Sleep -Seconds 5\")\n"
        "exit /b 0\n",
        encoding="utf-8",
    )
    budget = SupervisorBudget(
        idle_warning_seconds=0.1,
        idle_timeout_seconds=0.3,
        hard_timeout_seconds=1.0,
        poll_interval_seconds=0.05,
        max_iterations=1,
    )
    runner = NonInteractiveCodexRunner(tmp_path / "state", CodexCliResolver(fake), CodexRunnerConfig(budget=budget))
    run = runner.run(prompt, tmp_path, supervisor_iteration=1, supervisor_loop_id="idle-test")
    assert run.status is CodexRunStatus.TIMED_OUT
    assert run.pid is not None and not runner.process_alive(run.pid)
