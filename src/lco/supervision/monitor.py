"""Lightweight resource and process observations for long-running loops."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class ResourceSample:
    timestamp: float
    process_alive: bool
    child_process_count: int
    rss_bytes: int | None
    workspace_bytes: int
    log_bytes: int
    journal_bytes: int
    disk_free_bytes: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class ResourceMonitor:
    """Observe a supervisor process without making psutil mandatory."""

    @staticmethod
    def _alive(pid: int | None) -> bool:
        if pid is None or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except (OSError, ProcessLookupError):
            return False

    @staticmethod
    def _rss(pid: int | None) -> int | None:
        if pid is None:
            return None
        try:
            import psutil  # type: ignore[import-not-found,import-untyped]

            return int(psutil.Process(pid).memory_info().rss)
        except (ImportError, OSError, ValueError):
            return None

    @staticmethod
    def _children(pid: int | None) -> int:
        if pid is None:
            return 0
        try:
            import psutil  # type: ignore[import-not-found,import-untyped]

            return len(psutil.Process(pid).children(recursive=True))
        except (ImportError, OSError, ValueError):
            if os.name != "nt":
                return 0
            try:
                result = subprocess.run(
                    ["wmic", "process", "where", f"ParentProcessId={pid}", "get", "ProcessId"],
                    capture_output=True, text=True, timeout=2, check=False,
                )
                return max(0, len([line for line in result.stdout.splitlines() if line.strip()]) - 1)
            except (OSError, subprocess.SubprocessError):
                return 0

    @staticmethod
    def _size(path: Path) -> int:
        if path.is_file():
            try:
                return path.stat().st_size
            except OSError:
                return 0
        total = 0
        try:
            for child in path.rglob("*"):
                if child.is_file():
                    try:
                        total += child.stat().st_size
                    except OSError:
                        continue
        except OSError:
            return total
        return total

    def sample(self, *, pid: int | None, workspace: str | Path, log_paths: tuple[str | Path, ...] = ()) -> ResourceSample:
        workspace_path = Path(workspace).expanduser().resolve()
        log_bytes = sum(self._size(Path(item).expanduser().resolve()) for item in log_paths)
        disk = shutil.disk_usage(workspace_path)
        journal_bytes = sum(self._size(Path(item).expanduser().resolve()) for item in log_paths if str(item).casefold().endswith(".journal.jsonl"))
        return ResourceSample(
            timestamp=time.time(),
            process_alive=self._alive(pid),
            child_process_count=self._children(pid),
            rss_bytes=self._rss(pid),
            workspace_bytes=self._size(workspace_path),
            log_bytes=log_bytes,
            journal_bytes=journal_bytes,
            disk_free_bytes=int(disk.free),
        )

    @staticmethod
    def trend(samples: list[ResourceSample]) -> dict[str, Any]:
        if not samples:
            return {"samples": 0, "rss_growth_bytes": None, "workspace_growth_bytes": 0, "max_children": 0}
        first, last = samples[0], samples[-1]
        rss_growth = None if first.rss_bytes is None or last.rss_bytes is None else last.rss_bytes - first.rss_bytes
        return {
            "samples": len(samples),
            "rss_growth_bytes": rss_growth,
            "workspace_growth_bytes": last.workspace_bytes - first.workspace_bytes,
            "max_children": max(item.child_process_count for item in samples),
            "max_log_bytes": max(item.log_bytes for item in samples),
            "min_disk_free_bytes": min(item.disk_free_bytes for item in samples),
        }
