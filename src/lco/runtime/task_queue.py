from __future__ import annotations
from collections import deque
from .backlog_engine import ReadyTask

class RuntimeTaskQueue:
    def __init__(self) -> None: self._items: deque[ReadyTask] = deque()
    def put(self, task: ReadyTask) -> None: self._items.append(task)
    def get(self) -> ReadyTask | None: return self._items.popleft() if self._items else None
    def __len__(self) -> int: return len(self._items)
