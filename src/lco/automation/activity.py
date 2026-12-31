"""Typed activity bus for governed, observable computer control.

The bus is deliberately independent from Tkinter.  Workers publish events and
the GUI consumes a snapshot/history through its own ``after`` polling loop.
Only events emitted immediately around real desktop/browser input can enter
the active-control state; model inference and filesystem reads cannot turn the
indicator red.
"""
from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Callable
from uuid import uuid4


class ComputerActivityState(StrEnum):
    GRAY = "GRAY"
    THINKING = "THINKING"
    CONTROLLING = "CONTROLLING"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    PAUSED = "PAUSED"


class ComputerActivityEventType(StrEnum):
    CONTROL_REQUESTED = "CONTROL_REQUESTED"
    CONTROL_STARTED = "CONTROL_STARTED"
    WINDOW_FOCUSED = "WINDOW_FOCUSED"
    MOUSE_MOVED = "MOUSE_MOVED"
    CLICK_PERFORMED = "CLICK_PERFORMED"
    TEXT_TYPED = "TEXT_TYPED"
    PAGE_SCROLLED = "PAGE_SCROLLED"
    APPLICATION_OPENED = "APPLICATION_OPENED"
    BROWSER_NAVIGATED = "BROWSER_NAVIGATED"
    SCREENSHOT_CAPTURED = "SCREENSHOT_CAPTURED"
    USER_INPUT_DETECTED = "USER_INPUT_DETECTED"
    CONTROL_PAUSED = "CONTROL_PAUSED"
    CONTROL_RESUMED = "CONTROL_RESUMED"
    CONTROL_STOPPED = "CONTROL_STOPPED"
    CONTROL_FAILED = "CONTROL_FAILED"
    CONTROL_VERIFIED_COMPLETE = "CONTROL_VERIFIED_COMPLETE"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ComputerControlSession:
    """Immutable session identity plus mutable lifecycle fields in the bus."""

    session_id: str = field(default_factory=lambda: str(uuid4()))
    conversation_id: str = ""
    request_id: str = ""
    turn_id: str = ""
    action_id: str = ""
    active: bool = False
    paused: bool = False
    cancelled: bool = False
    started_at: str = ""
    last_activity_at: str = ""
    current_application: str = ""
    current_window_title: str = ""
    current_action: str = ""
    current_target: str = ""
    input_type: str = ""
    mouse_position: tuple[int, int] | None = None
    keyboard_active: bool = False
    screenshot_before: str = ""
    screenshot_after: str = ""
    verification_state: str = "PENDING"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ComputerActivityEvent:
    session_id: str
    request_id: str
    action_id: str
    event_type: ComputerActivityEventType
    status: str
    message_it: str
    turn_id: str = ""
    application: str = ""
    window_title: str = ""
    target: str = ""
    input_type: str = ""
    mouse_x: int = 0
    mouse_y: int = 0
    started_at: str = field(default_factory=_utc_now)
    elapsed_ms: float = 0.0
    cancellable: bool = True
    state: ComputerActivityState = ComputerActivityState.GRAY

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["event_type"] = self.event_type.value
        value["state"] = self.state.value
        return value


ActivityListener = Callable[[ComputerActivityEvent], None]


class ComputerActivityBus:
    """Thread-safe event bus with a bounded audit history and live snapshot."""

    def __init__(self, max_history: int = 500) -> None:
        self._lock = threading.RLock()
        self._listeners: list[ActivityListener] = []
        self._history: list[ComputerActivityEvent] = []
        self._max_history = max(20, max_history)
        self._session: ComputerControlSession | None = None
        self._state = ComputerActivityState.GRAY

    @property
    def state(self) -> ComputerActivityState:
        with self._lock:
            return self._state

    @property
    def session(self) -> ComputerControlSession | None:
        with self._lock:
            return self._session

    def subscribe(self, listener: ActivityListener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def history(self) -> tuple[ComputerActivityEvent, ...]:
        with self._lock:
            return tuple(self._history)

    def begin_session(
        self,
        *,
        conversation_id: str = "",
        request_id: str = "",
        turn_id: str = "",
        action_id: str = "",
        application: str = "",
        target: str = "",
    ) -> ComputerControlSession:
        now = _utc_now()
        session = ComputerControlSession(
            conversation_id=conversation_id,
            request_id=request_id or str(uuid4()),
            turn_id=turn_id,
            action_id=action_id or str(uuid4()),
            active=True,
            started_at=now,
            last_activity_at=now,
            current_application=application,
            current_target=target,
        )
        with self._lock:
            self._session = session
            self._state = ComputerActivityState.THINKING
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_REQUESTED,
                "REQUESTED",
                "Controllo del computer richiesto",
                turn_id=session.turn_id,
                application=application,
                target=target,
                state=ComputerActivityState.THINKING,
            )
        )
        return session

    def publish(self, event: ComputerActivityEvent) -> None:
        with self._lock:
            if event.event_type is ComputerActivityEventType.CONTROL_STARTED:
                self._state = event.state
            elif event.event_type is ComputerActivityEventType.CONTROL_PAUSED:
                self._state = ComputerActivityState.PAUSED
            elif event.event_type is ComputerActivityEventType.CONTROL_RESUMED:
                self._state = ComputerActivityState.CONTROLLING
            elif event.event_type is ComputerActivityEventType.USER_INPUT_DETECTED:
                self._state = ComputerActivityState.PAUSED
            elif event.event_type is ComputerActivityEventType.CONTROL_FAILED:
                self._state = ComputerActivityState.FAILED
            elif event.event_type is ComputerActivityEventType.CONTROL_VERIFIED_COMPLETE:
                self._state = ComputerActivityState.VERIFIED
            elif event.event_type is ComputerActivityEventType.CONTROL_STOPPED:
                self._state = event.state
            if self._session is not None and event.session_id == self._session.session_id:
                self._session = replace(
                    self._session,
                    paused=self._state is ComputerActivityState.PAUSED,
                    active=event.event_type is not ComputerActivityEventType.CONTROL_STOPPED,
                    cancelled=(
                        self._session.cancelled
                        or event.status in {"CANCELLED", "STOPPED_BY_USER"}
                    ),
                    last_activity_at=event.started_at,
                    current_application=event.application or self._session.current_application,
                    current_window_title=event.window_title or self._session.current_window_title,
                    current_action=event.event_type.value,
                    current_target=event.target or self._session.current_target,
                    input_type=event.input_type or self._session.input_type,
                    mouse_position=(event.mouse_x, event.mouse_y) if event.mouse_x or event.mouse_y else self._session.mouse_position,
                    keyboard_active=event.event_type is ComputerActivityEventType.TEXT_TYPED,
                    verification_state=(
                        "VERIFIED"
                        if event.event_type is ComputerActivityEventType.CONTROL_VERIFIED_COMPLETE
                        else "FAILED"
                        if event.event_type is ComputerActivityEventType.CONTROL_FAILED
                        else self._session.verification_state
                    ),
                )
            self._history.append(event)
            del self._history[:-self._max_history]
            listeners = tuple(self._listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:
                # Observers must never break the guarded action itself.
                continue

    def end_session(self, *, verified: bool, message: str = "") -> None:
        with self._lock:
            session = self._session
        if session is None:
            return
        event_type = (
            ComputerActivityEventType.CONTROL_VERIFIED_COMPLETE
            if verified
            else ComputerActivityEventType.CONTROL_FAILED
        )
        state = ComputerActivityState.VERIFIED if verified else ComputerActivityState.FAILED
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                event_type,
                "PASS" if verified else "FAILED",
                message or ("Controllo verificato" if verified else "Controllo non riuscito"),
                turn_id=session.turn_id,
                application=session.current_application,
                window_title=session.current_window_title,
                target=session.current_target,
                state=state,
            )
        )
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_STOPPED,
                "STOPPED",
                "Controllo del computer terminato",
                turn_id=session.turn_id,
                application=session.current_application,
                target=session.current_target,
                state=state,
            )
        )
        with self._lock:
            self._session = None
            self._state = state

    def cancel_session(self, message: str = "Controllo fermato dall'utente") -> None:
        with self._lock:
            session = self._session
        if session is None:
            return
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_STOPPED,
                "CANCELLED",
                message,
                turn_id=session.turn_id,
                application=session.current_application,
                window_title=session.current_window_title,
                target=session.current_target,
                state=ComputerActivityState.GRAY,
            )
        )
        with self._lock:
            self._session = None
            self._state = ComputerActivityState.GRAY

    def pause_session(self, message: str = "Controllo sospeso dall'utente") -> bool:
        with self._lock:
            session = self._session
        if session is None:
            return False
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_PAUSED,
                "PAUSED",
                message,
                turn_id=session.turn_id,
                application=session.current_application,
                window_title=session.current_window_title,
                target=session.current_target,
                state=ComputerActivityState.PAUSED,
            )
        )
        return True

    def resume_session(self, message: str = "Controllo ripreso dall'utente") -> bool:
        with self._lock:
            session = self._session
        if session is None or not session.paused:
            return False
        self.publish(
            ComputerActivityEvent(
                session.session_id,
                session.request_id,
                session.action_id,
                ComputerActivityEventType.CONTROL_RESUMED,
                "RUNNING",
                message,
                turn_id=session.turn_id,
                application=session.current_application,
                window_title=session.current_window_title,
                target=session.current_target,
                state=ComputerActivityState.CONTROLLING,
            )
        )
        return True


GLOBAL_COMPUTER_ACTIVITY_BUS = ComputerActivityBus()


__all__ = [
    "ComputerActivityBus",
    "ComputerActivityEvent",
    "ComputerActivityEventType",
    "ComputerActivityState",
    "ComputerControlSession",
    "GLOBAL_COMPUTER_ACTIVITY_BUS",
]
