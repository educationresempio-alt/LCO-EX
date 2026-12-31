from __future__ import annotations

from lco.automation.activity import (
    ComputerActivityEvent,
    ComputerActivityBus,
    ComputerActivityEventType,
    ComputerActivityState,
)
from lco.automation.input_monitor import PhysicalInputMonitor


def test_activity_bus_only_enters_controlling_on_control_started() -> None:
    bus = ComputerActivityBus()
    seen = []
    bus.subscribe(seen.append)
    session = bus.begin_session(request_id="req-1", action_id="act-1", target="Chrome")
    assert bus.state is ComputerActivityState.THINKING
    assert seen[-1].event_type is ComputerActivityEventType.CONTROL_REQUESTED

    bus.publish(
        seen[-1].__class__(
            session.session_id,
            session.request_id,
            session.action_id,
            ComputerActivityEventType.CONTROL_STARTED,
            "RUNNING",
            "Controllo del computer avviato",
            target="Chrome",
            state=ComputerActivityState.CONTROLLING,
        )
    )
    assert bus.state is ComputerActivityState.CONTROLLING
    bus.end_session(verified=True)
    assert bus.state is ComputerActivityState.VERIFIED
    assert any(
        event.event_type is ComputerActivityEventType.CONTROL_VERIFIED_COMPLETE
        for event in seen
    )


def test_activity_bus_pause_resume_and_failure_are_observable() -> None:
    bus = ComputerActivityBus()
    session = bus.begin_session(request_id="req-2", action_id="act-2")
    from lco.automation.activity import ComputerActivityEvent

    bus.publish(
        ComputerActivityEvent(
            session.session_id,
            session.request_id,
            session.action_id,
            ComputerActivityEventType.CONTROL_STARTED,
            "RUNNING",
            "start",
            state=ComputerActivityState.CONTROLLING,
        )
    )
    bus.publish(
        ComputerActivityEvent(
            session.session_id,
            session.request_id,
            session.action_id,
            ComputerActivityEventType.CONTROL_PAUSED,
            "PAUSED",
            "pause",
            state=ComputerActivityState.PAUSED,
        )
    )
    assert bus.state is ComputerActivityState.PAUSED
    bus.publish(
        ComputerActivityEvent(
            session.session_id,
            session.request_id,
            session.action_id,
            ComputerActivityEventType.CONTROL_FAILED,
            "FAILED",
            "failure",
            state=ComputerActivityState.FAILED,
        )
    )
    assert bus.state is ComputerActivityState.FAILED


def test_activity_bus_user_controls_pause_resume_and_cancel() -> None:
    bus = ComputerActivityBus()
    bus.begin_session(request_id="req-3", action_id="act-3")
    assert bus.pause_session() is True
    assert bus.state is ComputerActivityState.PAUSED
    assert bus.resume_session() is True
    assert bus.state is ComputerActivityState.CONTROLLING
    bus.cancel_session()
    assert bus.state is ComputerActivityState.GRAY
    assert bus.session is None


def test_input_monitor_distinguishes_synthetic_marker_and_pauses_on_injected_physical_event() -> None:
    bus = ComputerActivityBus()
    pauses: list[str] = []
    monitor = PhysicalInputMonitor(bus, lambda: pauses.append("paused"))
    session = bus.begin_session(request_id="req-input", turn_id="turn-input", action_id="act-input")
    bus.publish(
        ComputerActivityEvent(
            session.session_id,
            session.request_id,
            session.action_id,
            ComputerActivityEventType.CONTROL_STARTED,
            "RUNNING",
            "start",
            turn_id=session.turn_id,
            state=ComputerActivityState.CONTROLLING,
        )
    )
    monitor.mark_synthetic(seconds=1)
    monitor._detected("mouse", 10, 20)
    assert pauses == []
    monitor._synthetic_until = 0
    monitor._detected("keyboard", 0, 0)
    assert pauses == ["paused"]
    assert bus.state is ComputerActivityState.PAUSED
    assert bus.history()[-1].event_type is ComputerActivityEventType.USER_INPUT_DETECTED
    assert bus.history()[-1].request_id == "req-input"


def test_input_monitor_windows_hook_lifecycle_can_restart() -> None:
    bus = ComputerActivityBus()
    monitor = PhysicalInputMonitor(bus, lambda: None)
    monitor.start()
    monitor.close()
    assert monitor._thread is None
    assert monitor._thread_id == 0
    monitor.start()
    monitor.close()
    assert monitor._thread is None
    assert monitor._hooks == []
