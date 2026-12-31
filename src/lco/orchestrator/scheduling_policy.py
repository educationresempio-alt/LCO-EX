"""Deterministic scheduling-policy selection."""

from lco.core.graph_models import GraphPriority
from lco.core.scheduler_models import QueueEntry, SchedulingPolicy

PRIORITY_RANK = {
    GraphPriority.CRITICAL: 0,
    GraphPriority.HIGH: 1,
    GraphPriority.NORMAL: 2,
    GraphPriority.LOW: 3,
}


class SchedulingPolicySelector:
    def select(
        self,
        entries: list[QueueEntry],
        policy: SchedulingPolicy,
        manual_node_id: str | None = None,
    ) -> QueueEntry | None:
        if not entries:
            return None
        if policy is SchedulingPolicy.MANUAL:
            return next((entry for entry in entries if entry.node_id == manual_node_id), None)
        if policy is SchedulingPolicy.PRIORITY:
            return min(entries, key=lambda entry: (PRIORITY_RANK[entry.priority], entry.sequence))
        if policy is SchedulingPolicy.CRITICAL_PATH:
            return min(
                entries,
                key=lambda entry: (not entry.on_critical_path, entry.sequence),
            )
        if policy is SchedulingPolicy.FAIR:
            return min(
                entries,
                key=lambda entry: (
                    -int(entry.metadata.get("aging_steps", 0)),
                    PRIORITY_RANK[entry.priority],
                    entry.sequence,
                ),
            )
        return min(entries, key=lambda entry: entry.sequence)
