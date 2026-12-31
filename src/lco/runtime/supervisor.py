from __future__ import annotations
import json
import os
import time
from pathlib import Path
from .supervisor_lock import SupervisorLock
from .supervisor_state import WorkChainPolicy, WorkChainState
from .session_resume import SessionResumeManager
from .work_chain import WorkChainController


class ResidentRuntimeSupervisor:
    def __init__(
        self,
        root: Path,
        state_dir: Path | None = None,
        policy: WorkChainPolicy | None = None,
    ):
        self.root = root
        self.state_dir = state_dir or root / ".lco-state" / "supervisor"
        self.policy = (policy or WorkChainPolicy()).validate()
        self.lock = SupervisorLock(self.state_dir / "supervisor.lock")
        self.resume = SessionResumeManager(self.state_dir / "state.json")

    def run(self, watch: bool = False, idle_seconds: float = 60.0) -> WorkChainState:
        self.lock.acquire()
        try:
            state = self.resume.load() or WorkChainState(f"run-{os.getpid()}")
            state, audits = WorkChainController(
                self.root, self.state_dir, self.policy
            ).run(state)
            if watch and state.stop_reason == "EMPTY":
                state.status = "IDLE_WAITING"
                state.stop_reason = "IDLE_WAITING"
                self.resume.save(state)
                deadline = time.monotonic() + max(0.0, idle_seconds)
                while time.monotonic() < deadline:
                    self.state_dir.joinpath("heartbeat").write_text(
                        f"pid={os.getpid()} status=IDLE_WAITING", encoding="utf-8"
                    )
                    if (self.state_dir / "stop.request").exists():
                        state.status = "STOPPED"
                        state.stop_reason = "STOPPED"
                        break
                    time.sleep(min(2.0, max(0.1, deadline - time.monotonic())))
            self.resume.save(state)
            (self.state_dir / "audit.json").write_text(
                json.dumps([a.__dict__ for a in audits], indent=2), encoding="utf-8"
            )
            (self.state_dir / "checkpoint.json").write_text(
                json.dumps(
                    {"state": state.as_dict(), "audit_count": len(audits)},
                    sort_keys=True,
                    indent=2,
                ),
                encoding="utf-8",
            )
            return state
        finally:
            self.lock.release()
