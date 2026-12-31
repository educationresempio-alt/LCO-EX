from __future__ import annotations
from pathlib import Path
from .codex_worker import CodexDelegationSession, CodexProcessWorker
from .supervisor_lock import SupervisorHeartbeat
from .supervisor_state import (
    WorkChainAudit,
    WorkChainPolicy,
    WorkChainState,
    WorkChainStopReason,
)
from .continuous_runner import ProblemIngestionEngine, WorkPackageGenerator


class WorkChainController:
    def __init__(self, root: Path, state_dir: Path, policy: WorkChainPolicy, worker: CodexProcessWorker | None = None):
        self.root, self.state_dir, self.policy = root, state_dir, policy.validate()
        self.worker = worker or CodexProcessWorker(root)
        self.heartbeat = SupervisorHeartbeat(state_dir / "heartbeat")

    def run(self, state: WorkChainState) -> tuple[WorkChainState, list[WorkChainAudit]]:
        problems = ProblemIngestionEngine(self.root).ingest()
        audits = []
        for problem in problems[: self.policy.max_cycles]:
            if (self.state_dir / "stop.request").exists():
                state.status = "STOPPED"
                state.stop_reason = WorkChainStopReason.STOPPED
                break
            if (self.state_dir / "pause.request").exists():
                state.status = "PAUSED"
                state.stop_reason = WorkChainStopReason.PAUSED
                break
            state.cycle += 1
            state.current_problem = problem.problem_id
            state.status = "RUNNING"
            self.heartbeat.beat(state.cycle)
            package = WorkPackageGenerator().generate(
                problem, f"supervisor-{state.cycle}"
            )
            prompt = f"Implement only the scoped problem: {package.objective}. Restrict changes to the LCO repository. Run targeted tests and report files changed. Do not access credentials or network services."
            result = self.worker.run(
                CodexDelegationSession(
                    f"cycle-{state.cycle}", problem.problem_id, prompt[:240]
                ),
                prompt,
                self.policy.timeout_seconds,
                write=True,
            )
            audits.append(
                WorkChainAudit(
                    state.cycle,
                    problem.problem_id,
                    result.status,
                    result.exit_code,
                    result.duration_ms,
                    result.files_changed,
                )
            )
            if result.status != "COMPLETED":
                state.status = "BLOCKED"
                state.stop_reason = result.status
                break
        else:
            state.status = "STOPPED"
            state.stop_reason = WorkChainStopReason.EMPTY
        return state, audits
