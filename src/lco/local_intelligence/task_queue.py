"""Persistent dependency-aware task queue for long local work."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable

from .models import OperationalProfile, QueueTaskState


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class IntelligenceTask:
    task_id: str
    objective: str
    priority: int = 50
    dependencies: tuple[str, ...] = ()
    state: QueueTaskState = QueueTaskState.PENDING
    attempts: int = 0
    max_attempts: int = 3
    profile: OperationalProfile = OperationalProfile.BALANCED
    model_alias: str = "LCO AI"
    handler: str = ""
    max_seconds: float = 900.0
    max_context_characters: int = 24_000
    evidence: list[str] = field(default_factory=list)
    completion_criteria: tuple[str, ...] = ()
    resource_usage: dict[str, float] = field(default_factory=dict)
    checkpoint: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["state"] = self.state.value
        payload["profile"] = self.profile.value
        payload["dependencies"] = list(self.dependencies)
        payload["completion_criteria"] = list(self.completion_criteria)
        return payload


class PersistentIntelligenceTaskQueue:
    SCHEMA_VERSION = "lco.intelligence-queue.v1"

    def __init__(
        self, path: Path = Path(".lco-state/local-intelligence/task-queue.json")
    ) -> None:
        self.path = path
        self._tasks: dict[str, IntelligenceTask] = {}
        self._load()

    def add(self, task: IntelligenceTask) -> None:
        if task.task_id in self._tasks:
            raise ValueError(f"duplicate task: {task.task_id}")
        if task.task_id in task.dependencies:
            raise ValueError("task cannot depend on itself")
        self._tasks[task.task_id] = task
        try:
            self._validate_acyclic()
        except ValueError:
            self._tasks.pop(task.task_id, None)
            raise
        self.refresh()

    def refresh(self) -> tuple[IntelligenceTask, ...]:
        completed = {
            task_id
            for task_id, task in self._tasks.items()
            if task.state is QueueTaskState.COMPLETED
        }
        for task in self._tasks.values():
            if task.state not in {QueueTaskState.PENDING, QueueTaskState.READY}:
                continue
            missing = [item for item in task.dependencies if item not in self._tasks]
            failed = [
                item
                for item in task.dependencies
                if item in self._tasks
                and self._tasks[item].state
                in {QueueTaskState.FAILED, QueueTaskState.BLOCKED, QueueTaskState.CANCELLED}
            ]
            if missing or failed:
                task.state = QueueTaskState.BLOCKED
            elif set(task.dependencies) <= completed:
                task.state = QueueTaskState.READY
            else:
                task.state = QueueTaskState.PENDING
            task.updated_at = _now()
        self._save()
        return self.tasks()

    def next_ready(self) -> IntelligenceTask | None:
        self.refresh()
        items = [task for task in self._tasks.values() if task.state is QueueTaskState.READY]
        items.sort(key=lambda task: (-task.priority, task.created_at, task.task_id))
        return items[0] if items else None

    def transition(
        self,
        task_id: str,
        state: QueueTaskState,
        *,
        evidence: str = "",
        checkpoint: dict[str, Any] | None = None,
    ) -> IntelligenceTask:
        task = self._tasks[task_id]
        allowed = {
            QueueTaskState.READY: {
                QueueTaskState.RUNNING,
                QueueTaskState.CANCELLED,
                QueueTaskState.BLOCKED,
            },
            QueueTaskState.RUNNING: {
                QueueTaskState.PAUSED,
                QueueTaskState.COMPLETED,
                QueueTaskState.FAILED,
                QueueTaskState.BLOCKED,
                QueueTaskState.CANCELLED,
            },
            QueueTaskState.PAUSED: {
                QueueTaskState.RUNNING,
                QueueTaskState.CANCELLED,
            },
            QueueTaskState.FAILED: {
                QueueTaskState.READY,
                QueueTaskState.BLOCKED,
            },
        }
        if state not in allowed.get(task.state, set()):
            raise ValueError(f"invalid task transition: {task.state} -> {state}")
        if state is QueueTaskState.RUNNING:
            task.attempts += 1
            if task.attempts > task.max_attempts:
                task.state = QueueTaskState.BLOCKED
                task.evidence.append("retry budget exhausted")
                self._save()
                return task
        task.state = state
        if evidence:
            task.evidence.append(evidence[:2000])
        if checkpoint is not None:
            task.checkpoint = checkpoint
        task.updated_at = _now()
        self._save()
        return task

    def tasks(self) -> tuple[IntelligenceTask, ...]:
        return tuple(
            sorted(self._tasks.values(), key=lambda task: (-task.priority, task.task_id))
        )

    def metrics(self) -> dict[str, object]:
        counts = {
            state.value: sum(task.state is state for task in self._tasks.values())
            for state in QueueTaskState
        }
        running = next(
            (task for task in self._tasks.values() if task.state is QueueTaskState.RUNNING),
            None,
        )
        return {
            "counts": counts,
            "current_task": running.task_id if running else None,
            "total_attempts": sum(task.attempts for task in self._tasks.values()),
        }

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "schema_version": self.SCHEMA_VERSION,
                    "tasks": [task.as_dict() for task in self.tasks()],
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)

    def _load(self) -> None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for item in payload.get("tasks", ()):
            try:
                task = IntelligenceTask(
                    **{
                        **item,
                        "dependencies": tuple(item.get("dependencies", ())),
                        "completion_criteria": tuple(
                            item.get("completion_criteria", ())
                        ),
                        "state": QueueTaskState(item["state"]),
                        "profile": OperationalProfile(item["profile"]),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
            self._tasks[task.task_id] = task

    def _validate_acyclic(self) -> None:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(task_id: str) -> None:
            if task_id in visiting:
                raise ValueError("task dependency cycle")
            if task_id in visited:
                return
            visiting.add(task_id)
            task = self._tasks[task_id]
            for dependency in task.dependencies:
                if dependency in self._tasks:
                    visit(dependency)
            visiting.remove(task_id)
            visited.add(task_id)

        for identifier in self._tasks:
            visit(identifier)


class IntelligenceQueueRunner:
    """Background runner for explicitly registered handlers only."""

    def __init__(
        self,
        task_queue: PersistentIntelligenceTaskQueue,
        handlers: dict[str, Callable[[IntelligenceTask], dict[str, Any]]],
    ) -> None:
        self.task_queue = task_queue
        self.handlers = dict(handlers)
        self._stop = threading.Event()
        self._pause = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._pause.clear()
        self._thread = threading.Thread(
            target=self._run, name="lco-intelligence-queue", daemon=True
        )
        self._thread.start()

    def pause(self) -> None:
        self._pause.set()

    def resume(self) -> None:
        self._pause.clear()
        self.start()

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> bool:
        if self._thread is None:
            return True
        self._thread.join(timeout)
        return not self._thread.is_alive()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._pause.is_set():
                self._stop.wait(0.05)
                continue
            task = self.task_queue.next_ready()
            if task is None:
                return
            handler = self.handlers.get(task.handler)
            if handler is None:
                self.task_queue.transition(
                    task.task_id,
                    QueueTaskState.BLOCKED,
                    evidence=f"handler not registered: {task.handler}",
                )
                continue
            self.task_queue.transition(
                task.task_id,
                QueueTaskState.RUNNING,
                checkpoint={"phase": "started", "at": _now()},
            )
            started = time.perf_counter()
            try:
                result = handler(task)
                elapsed = time.perf_counter() - started
                task.resource_usage["elapsed_seconds"] = round(elapsed, 4)
                evidence = json.dumps(result, sort_keys=True)[:2000]
                if bool(result.get("completed")):
                    self.task_queue.transition(
                        task.task_id,
                        QueueTaskState.COMPLETED,
                        evidence=evidence,
                        checkpoint={"phase": "completed", "at": _now()},
                    )
                else:
                    self.task_queue.transition(
                        task.task_id,
                        QueueTaskState.FAILED,
                        evidence=evidence,
                        checkpoint={"phase": "failed", "at": _now()},
                    )
            except Exception as exc:
                self.task_queue.transition(
                    task.task_id,
                    QueueTaskState.FAILED,
                    evidence=f"{type(exc).__name__}: {str(exc)[:500]}",
                    checkpoint={"phase": "failed", "at": _now()},
                )
