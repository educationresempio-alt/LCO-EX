# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-10 state-store contract.
from __future__ import annotations

from lco.core.execution_core_models import ExecutionSession

from .persistence import JsonPersistence, persistence_lock


class StateStore:
    def save(self, session: ExecutionSession) -> ExecutionSession:
        raise NotImplementedError

    def load(self, session_id: str) -> ExecutionSession:
        raise NotImplementedError

    def list(self) -> list[ExecutionSession]:
        raise NotImplementedError

    def remove(self, session_id: str) -> None:
        raise NotImplementedError


class InMemoryStateStore(StateStore):
    def __init__(self) -> None:
        self._sessions: dict[str, ExecutionSession] = {}

    def save(self, session: ExecutionSession) -> ExecutionSession:
        self._sessions[session.session_id] = session.model_copy(deep=True)
        return session

    def load(self, session_id: str) -> ExecutionSession:
        if session_id not in self._sessions:
            raise KeyError(session_id)
        return self._sessions[session_id].model_copy(deep=True)

    def list(self) -> list[ExecutionSession]:
        return [
            self._sessions[session_id].model_copy(deep=True)
            for session_id in sorted(self._sessions)
        ]

    def remove(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)


class PersistentStateStore(StateStore):
    """State store backed by the existing atomic JSON persistence contract."""

    def __init__(self, persistence: JsonPersistence) -> None:
        self.persistence = persistence

    def save(self, session: ExecutionSession) -> ExecutionSession:
        self.persistence.save(
            self._key(session.session_id), session.model_dump(mode="json")
        )
        return session

    def load(self, session_id: str) -> ExecutionSession:
        return ExecutionSession.model_validate(
            self.persistence.load(self._key(session_id))
        )

    def list(self) -> list[ExecutionSession]:
        return [
            self.load(path.stem.removeprefix("session-"))
            for path in sorted(self.persistence.directory.glob("session-*.json"))
        ]

    def remove(self, session_id: str) -> None:
        target = self.persistence.directory / f"{self._key(session_id)}.json"
        with persistence_lock(self.persistence.directory):
            target.unlink(missing_ok=True)

    @staticmethod
    def _key(session_id: str) -> str:
        return f"session-{session_id}"
