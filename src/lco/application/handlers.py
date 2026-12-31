"""Explicit local handler registry; no dynamic code loading is permitted."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from lco.core.models import TaskRequest


class HandlerNotFoundError(LookupError):
    """Raised when a requested handler was not registered explicitly."""


class HandlerRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, Callable[[TaskRequest], Any]] = {}

    def register(self, name: str, handler: Callable[[TaskRequest], Any]) -> None:
        if not name.strip() or name in self._handlers:
            raise ValueError("handler name must be unique and non-empty")
        self._handlers[name] = handler

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def resolve(self, name: str) -> Callable[[TaskRequest], Any]:
        try:
            return self._handlers[name]
        except KeyError as exc:
            raise HandlerNotFoundError(name) from exc

    def execute(self, request: TaskRequest) -> Any:
        name = str(request.metadata.get("handler", ""))
        handler = self.resolve(name)
        return handler(request)
