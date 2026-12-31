from pathlib import Path

from lco.runtime.supervisor_lock import SupervisorHeartbeat, SupervisorLock
from lco.runtime.supervisor_state import WorkChainPolicy, WorkChainState
from lco.runtime.session_resume import SessionResumeManager


def test_supervisor_lock_is_single_instance(tmp_path: Path):
    lock = SupervisorLock(tmp_path / "lock")
    lock.acquire()
    try:
        try:
            SupervisorLock(tmp_path / "lock").acquire()
        except RuntimeError:
            pass
        else:
            raise AssertionError("second supervisor lock was accepted")
    finally:
        lock.release()


def test_heartbeat_and_resume(tmp_path: Path):
    heartbeat = tmp_path / "heartbeat"
    SupervisorHeartbeat(heartbeat).beat(2)
    assert "cycle=2" in heartbeat.read_text(encoding="utf-8")
    manager = SessionResumeManager(tmp_path / "state.json")
    manager.save(WorkChainState("run-1", cycle=2, current_problem="PA-005"))
    restored = manager.load()
    assert restored is not None
    assert restored.current_problem == "PA-005"


def test_work_chain_policy_rejects_invalid_values():
    try:
        WorkChainPolicy(max_cycles=0).validate()
    except ValueError:
        pass
    else:
        raise AssertionError("invalid policy accepted")
