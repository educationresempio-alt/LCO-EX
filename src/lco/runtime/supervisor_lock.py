from __future__ import annotations
import os
from pathlib import Path


class SupervisorLock:
    def __init__(self, path: Path):
        self.path = path

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            raise RuntimeError("supervisor already running")
        self.path.write_text(str(os.getpid()), encoding="utf-8")

    def release(self) -> None:
        if self.path.exists():
            self.path.unlink()


class SupervisorHeartbeat:
    def __init__(self, path: Path):
        self.path = path

    def beat(self, cycle: int) -> None:
        self.path.write_text(f"pid={os.getpid()} cycle={cycle}", encoding="utf-8")
