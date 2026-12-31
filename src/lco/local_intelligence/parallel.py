"""Bounded parallel execution for independent local evidence work."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable, Generic, Iterable, TypeVar


InputT = TypeVar("InputT")
OutputT = TypeVar("OutputT")


@dataclass(frozen=True)
class ParallelResult(Generic[InputT, OutputT]):
    item: InputT
    value: OutputT | None
    error: str = ""


class GovernedParallelExecutor:
    def __init__(self, max_workers: int) -> None:
        if not 1 <= max_workers <= 32:
            raise ValueError("parallel worker count must be between 1 and 32")
        self.max_workers = max_workers

    def map_independent(
        self, items: Iterable[InputT], operation: Callable[[InputT], OutputT]
    ) -> tuple[ParallelResult[InputT, OutputT], ...]:
        ordered = list(items)
        if self.max_workers == 1 or len(ordered) < 2:
            return tuple(self._run(item, operation) for item in ordered)
        completed: dict[int, ParallelResult[InputT, OutputT]] = {}
        with ThreadPoolExecutor(
            max_workers=min(self.max_workers, len(ordered)),
            thread_name_prefix="lco-local",
        ) as executor:
            futures: dict[Future[OutputT], tuple[int, InputT]] = {
                executor.submit(operation, item): (index, item)
                for index, item in enumerate(ordered)
            }
            for future in as_completed(futures):
                index, item = futures[future]
                try:
                    completed[index] = ParallelResult(item, future.result())
                except Exception as exc:
                    completed[index] = ParallelResult(
                        item, None, f"{type(exc).__name__}: {str(exc)[:300]}"
                    )
        return tuple(completed[index] for index in range(len(ordered)))

    @staticmethod
    def _run(
        item: InputT, operation: Callable[[InputT], OutputT]
    ) -> ParallelResult[InputT, OutputT]:
        try:
            return ParallelResult(item, operation(item))
        except Exception as exc:
            return ParallelResult(
                item, None, f"{type(exc).__name__}: {str(exc)[:300]}"
            )
