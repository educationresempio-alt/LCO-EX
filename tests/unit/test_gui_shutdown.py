from __future__ import annotations

from types import SimpleNamespace

from lco.gui.automation_view import AutomationView
from lco.gui.shell import ApplicationShell


def test_automation_close_stops_controller() -> None:
    class Controller:
        stopped = False

        def stop(self) -> None:
            self.stopped = True

    view = SimpleNamespace(
        controller=Controller(),
        status=SimpleNamespace(set=lambda _value: None),
    )
    view._stop = lambda: AutomationView._stop(view)  # type: ignore[attr-defined]
    AutomationView.close(view)  # type: ignore[arg-type]

    assert view.controller.stopped is True


def test_gui_controller_uses_shell_indicator_only(monkeypatch) -> None:
    created: list[tuple[object, bool]] = []

    class Controller:
        stopped = False

        def __init__(self, path, *, indicator: bool) -> None:
            created.append((path, indicator))

    monkeypatch.setattr("lco.gui.automation_view.DesktopController", Controller)
    view = SimpleNamespace(controller=None)

    controller = AutomationView._get_controller(view)  # type: ignore[arg-type]

    assert controller is view.controller
    assert created[0][1] is False


def test_shell_close_always_destroys_root(monkeypatch) -> None:
    destroyed: list[bool] = []
    recorded: list[str] = []

    class BrokenView:
        def close(self) -> None:
            raise RuntimeError("optional panel failed")

    root = SimpleNamespace(destroy=lambda: destroyed.append(True))
    shell = SimpleNamespace(
        winfo_toplevel=lambda: root,
        usability=SimpleNamespace(record=lambda *args, **kwargs: None),
        onboarding=None,
        views={"broken": BrokenView()},
        _stop_activity_pulse=lambda: None,
        _hide_control_overlay=lambda: None,
        _activity_unsubscribe=lambda: None,
        _audit_shutdown=lambda *args: None,
    )
    monitor = SimpleNamespace(
        record_exception=lambda error, **kwargs: recorded.append(str(error)),
        restore=lambda: None,
    )
    monkeypatch.setattr("lco.gui.shell.GLOBAL_THREAD_MONITOR", monitor)

    ApplicationShell.close(shell)  # type: ignore[arg-type]

    assert destroyed == [True]
    assert recorded == ["optional panel failed"]
