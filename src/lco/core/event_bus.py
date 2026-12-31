# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered tests and event-bus call sites.

from collections import defaultdict
from typing import Any, Callable
from .events import Event

class EventBus:
    def __init__(self) -> None:
        self._subscribers: dict[Any, list[Callable[[Event], None]]] = defaultdict(list)

    def subscribe(self, event_type: Any, callback: Callable[[Event], None]) -> None:
        self._subscribers[event_type].append(callback)

    def publish(self, event: Event) -> None:
        for callback in (*self._subscribers.get(None, []), *self._subscribers.get(event.event_type, [])):
            callback(event)
