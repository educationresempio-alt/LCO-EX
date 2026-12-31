"""Central capture of uncaught worker-thread failures for GUI certification."""
from __future__ import annotations

import json
import queue
import threading
import traceback
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Callable


@dataclass(frozen=True)
class ThreadFailure:
    timestamp: str
    thread_name: str
    exception_type: str
    message: str
    traceback_text: str
    request_id: str = ""


class GuiThreadExceptionMonitor:
    """Install one process-wide hook and expose failures through a safe queue."""

    def __init__(self, audit_path: Path) -> None:
        self.audit_path = audit_path
        self.failures: queue.Queue[ThreadFailure] = queue.Queue()
        self._previous: Callable[[threading.ExceptHookArgs], object] | None = None
        self._write_lock = threading.Lock()

    def install(self) -> None:
        if self._previous is not None:
            return
        self._previous = threading.excepthook
        threading.excepthook = self._hook

    def restore(self) -> None:
        if self._previous is None:
            return
        threading.excepthook = self._previous
        self._previous = None

    def _hook(self, args: threading.ExceptHookArgs) -> None:
        error = args.exc_value or RuntimeError("Eccezione worker senza dettaglio")
        failure = ThreadFailure(
            timestamp=datetime.now(UTC).isoformat(),
            thread_name=args.thread.name if args.thread else "worker",
            exception_type=getattr(args.exc_type, "__name__", "Exception"),
            message=str(error),
            traceback_text=self._format_traceback(args.exc_type, error, args.exc_traceback),
            request_id=str(getattr(args.thread, "lco_request_id", "")) if args.thread else "",
        )
        self.failures.put(failure)
        self._append_audit(failure)

    def drain(self) -> tuple[ThreadFailure, ...]:
        items: list[ThreadFailure] = []
        try:
            while True:
                items.append(self.failures.get_nowait())
        except queue.Empty:
            return tuple(items)

    def record_exception(
        self,
        error: BaseException,
        *,
        request_id: str = "",
        thread_name: str = "tk-main",
    ) -> ThreadFailure:
        """Record a caught lifecycle failure using the same audit as workers."""
        failure = ThreadFailure(
            timestamp=datetime.now(UTC).isoformat(),
            thread_name=thread_name,
            exception_type=type(error).__name__,
            message=str(error),
            traceback_text="".join(
                traceback.format_exception(type(error), error, error.__traceback__)
            )[-8000:],
            request_id=request_id,
        )
        self.failures.put(failure)
        self._append_audit(failure)
        return failure

    def _append_audit(self, failure: ThreadFailure) -> None:
        with self._write_lock:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self.audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(asdict(failure), ensure_ascii=False, sort_keys=True) + "\n")

    @staticmethod
    def _format_traceback(
        exc_type: type[BaseException],
        exc_value: BaseException,
        tb: TracebackType | None,
    ) -> str:
        return "".join(traceback.format_exception(exc_type, exc_value, tb))[-8000:]


GLOBAL_THREAD_MONITOR = GuiThreadExceptionMonitor(
    Path.home() / ".lco" / "logs" / "thread-errors.jsonl"
)


__all__ = ["GLOBAL_THREAD_MONITOR", "GuiThreadExceptionMonitor", "ThreadFailure"]
