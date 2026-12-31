"""Atomic JSON persistence with conservative schema and process locking."""
from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 2


class PersistenceLockError(RuntimeError):
    """Raised when another process owns the persistence lock."""


@contextmanager
def persistence_lock(directory: Path, timeout: float = 2.0):
    lock_path = directory / ".lco.persistence.lock"
    deadline = time.monotonic() + timeout
    fd: int | None = None
    while fd is None:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
        except FileExistsError:
            try:
                if time.time() - lock_path.stat().st_mtime > timeout * 5:
                    lock_path.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise PersistenceLockError(f"persistence lock is active: {lock_path}")
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


class JsonPersistence:
    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, key: str, value: Any) -> Path:
        target = self.directory / f"{key}.json"
        fd, temporary = tempfile.mkstemp(dir=self.directory, prefix=".tmp-", suffix=".json")
        os.close(fd)
        payload = dict(value) if isinstance(value, dict) else value
        if isinstance(payload, dict):
            payload.setdefault("_schema_version", SCHEMA_VERSION)
        with persistence_lock(self.directory):
            try:
                Path(temporary).write_text(json.dumps(payload, sort_keys=True, indent=2, default=str), encoding="utf-8")
                os.replace(temporary, target)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        return target

    def load(self, key: str) -> dict[str, Any]:
        target = self.directory / f"{key}.json"
        if not target.exists():
            raise FileNotFoundError(target)
        try:
            value = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"corrupt persistence: {target}") from exc
        if not isinstance(value, dict):
            raise ValueError(f"invalid persisted object: {target}")
        return value
