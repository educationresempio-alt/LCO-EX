"""Application service protocol used by the controller boundary."""
from __future__ import annotations

from typing import Protocol, Any


class AppController(Protocol):
    """Marker protocol for UI/CLI adapters; concrete implementation is CoreAppController."""

    def create_task(self, value: Any) -> Any: ...
