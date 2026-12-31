from __future__ import annotations

import threading
from pathlib import Path

from lco.gui.thread_guard import GuiThreadExceptionMonitor


def test_worker_exception_is_captured_with_request_id_and_blocks_silent_success(tmp_path: Path) -> None:
    monitor = GuiThreadExceptionMonitor(tmp_path / "thread-errors.jsonl")
    monitor.install()

    def fail() -> None:
        raise RuntimeError("errore worker riprodotto")

    worker = threading.Thread(target=fail, name="lco-test-worker")
    setattr(worker, "lco_request_id", "req-thread-1")
    worker.start()
    worker.join(timeout=2)
    failures = monitor.drain()
    monitor.restore()

    assert len(failures) == 1
    assert failures[0].request_id == "req-thread-1"
    assert failures[0].exception_type == "RuntimeError"
    assert "errore worker riprodotto" in failures[0].message
    assert (tmp_path / "thread-errors.jsonl").is_file()


def test_caught_lifecycle_exception_uses_same_audit(tmp_path: Path) -> None:
    monitor = GuiThreadExceptionMonitor(tmp_path / "thread-errors.jsonl")

    failure = monitor.record_exception(
        RuntimeError("close failed"),
        request_id="application-close",
    )

    assert failure.request_id == "application-close"
    assert failure.thread_name == "tk-main"
    assert monitor.drain() == (failure,)
    assert "close failed" in (tmp_path / "thread-errors.jsonl").read_text(encoding="utf-8")
