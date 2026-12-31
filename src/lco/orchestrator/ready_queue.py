"""Stable, duplicate-free scheduler queue synchronized with ExecutionPlan."""

import hashlib
from collections.abc import Callable
from datetime import datetime

from lco.core.graph_models import ExecutionPlan
from lco.core.scheduler_models import (
    QueueEntry,
    QueueMetrics,
    QueueSnapshot,
    ResourceType,
    SchedulingPolicy,
)

from .scheduling_policy import PRIORITY_RANK


class ReadyQueueManager:
    def __init__(
        self,
        scheduler_id: str = "",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        from lco.core.models import utc_now

        self.scheduler_id = scheduler_id
        self.clock = clock or utc_now
        self._entries: dict[str, QueueEntry] = {}
        self._sequence = 0
        self.metrics = QueueMetrics()
        self.quarantined: list[QueueEntry] = []
        self._total_wait = 0.0

    def enqueue(self, entry: QueueEntry) -> bool:
        if not entry.task_id:
            entry.task_id = entry.node_id
        if entry.node_id in self._entries:
            self.metrics.rejected_entry_count += 1
            return False
        entry.sequence = self._sequence
        entry.enqueued_at = self.clock()
        entry.waiting_since = entry.enqueued_at
        self._sequence += 1
        self._entries[entry.node_id] = entry
        self.metrics.enqueue_count += 1
        self.metrics.queued_count += 1
        self._sizes()
        return True

    add = enqueue

    def dequeue(self) -> QueueEntry | None:
        item = self.peek()
        return self.remove(item.node_id) if item else None

    def remove(self, node_id: str) -> QueueEntry | None:
        entry = self._entries.pop(node_id, None)
        if entry is not None:
            wait = max(0.0, (self.clock() - entry.waiting_since).total_seconds())
            self.metrics.dequeue_count += 1
            self.metrics.dequeued_count += 1
            self.metrics.max_wait_seconds = max(self.metrics.max_wait_seconds, wait)
            self._total_wait += wait
            self.metrics.average_wait_seconds = self._total_wait / self.metrics.dequeue_count
            self._sizes()
        return entry

    def peek(self) -> QueueEntry | None:
        values = self.entries()
        return values[0] if values else None

    def entries(self) -> list[QueueEntry]:
        return sorted(self._entries.values(), key=lambda entry: entry.sequence)

    def refresh(self, plan: ExecutionPlan) -> None:
        desired = [
            QueueEntry(
                task_id=item.task_id,
                node_id=item.node_id,
                workflow_id=plan.workflow_id,
                priority=item.priority,
                critical_path_rank=(
                    plan.critical_path.nodes.index(item.node_id) + 1
                    if item.node_id in plan.critical_path.nodes
                    else 0
                ),
                estimated_duration=item.estimated_duration,
                required_resources=self._resources(item.metadata),
                resources=self._resources(item.metadata),
                metadata=item.metadata,
                on_critical_path=item.node_id in plan.critical_path.nodes,
            )
            for item in plan.ready_items
        ]
        self.sync(desired)

    def sync(self, desired: list[QueueEntry]) -> None:
        desired_ids = {entry.node_id for entry in desired}
        for node_id in set(self._entries) - desired_ids:
            removed = self.remove(node_id)
            if removed is not None:
                self.quarantined.append(removed)
                self.metrics.rejected_entry_count += 1
        for entry in desired:
            self.enqueue(entry)

    def reorder(self, policy: SchedulingPolicy) -> None:
        ordered = sorted(self.entries(), key=lambda item: self._sort_key(item, policy))
        for sequence, entry in enumerate(ordered):
            entry.sequence = sequence
        self.metrics.reorder_count += 1

    @staticmethod
    def _sort_key(item: QueueEntry, policy: SchedulingPolicy) -> tuple[int, int, int, int]:
        if policy is SchedulingPolicy.PRIORITY:
            return (PRIORITY_RANK[item.priority], 0, 0, item.sequence)
        if policy is SchedulingPolicy.CRITICAL_PATH:
            return (int(not item.on_critical_path), PRIORITY_RANK[item.priority], 0, item.sequence)
        if policy is SchedulingPolicy.FAIR:
            return (
                -int(item.metadata.get("aging_steps", 0)),
                PRIORITY_RANK[item.priority],
                0,
                item.sequence,
            )
        return (0, 0, 0, item.sequence)

    def snapshot(self, policy: SchedulingPolicy) -> QueueSnapshot:
        entries = [entry.model_copy(deep=True) for entry in self.entries()]
        checksum = hashlib.sha256("|".join(item.node_id for item in entries).encode()).hexdigest()
        return QueueSnapshot(
            scheduler_id=self.scheduler_id,
            policy=policy,
            ordered_entries=entries,
            entries=entries,
            queue_size=len(entries),
            waiting_count=len(entries),
            checksum=checksum,
            metrics=self.metrics.model_copy(deep=True),
        )

    def size(self) -> int:
        return len(self._entries)

    def is_empty(self) -> bool:
        return not self._entries

    def _sizes(self) -> None:
        self.metrics.current_size = len(self._entries)
        self.metrics.max_size = max(self.metrics.max_size, len(self._entries))
        self.metrics.peak_queue_size = self.metrics.max_size

    @staticmethod
    def _resources(metadata: dict[str, object]) -> set[ResourceType]:
        values = metadata.get("resources", [ResourceType.CPU_SLOT.value])
        if not isinstance(values, list):
            return {ResourceType.CPU_SLOT}
        return {ResourceType(str(value)) for value in values}

    def __len__(self) -> int:
        return self.size()
