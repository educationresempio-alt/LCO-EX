"""Chronological workflow history and immutable audit derivation."""

from uuid import NAMESPACE_URL, uuid5

from lco.core.events import Event
from lco.core.workflow_observability_models import AuditEntry, AuditTrail, WorkflowHistory


class WorkflowHistoryBuilder:
    def build(self, workflow_id: str, events: list[Event]) -> WorkflowHistory:
        ordered = sorted(events, key=lambda event: (event.timestamp, event.event_id))
        return WorkflowHistory(
            workflow_id=workflow_id,
            events=ordered,
            state_sequence=[
                event.event_type for event in ordered if event.event_type.startswith("Workflow")
            ],
            task_sequence=[
                str(event.payload["task_id"]) for event in ordered if "task_id" in event.payload
            ],
        )

    def audit(self, workflow_id: str, events: list[Event]) -> AuditTrail:
        entries = [
            AuditEntry(
                audit_id=str(uuid5(NAMESPACE_URL, event.event_id)),
                workflow_id=workflow_id,
                correlation_id=getattr(event, "correlation_id", ""),
                timestamp=event.timestamp,
                action=event.event_type,
                actor=getattr(event, "source", ""),
                event_id=event.event_id,
                details=event.payload,
            )
            for event in sorted(events, key=lambda item: (item.timestamp, item.event_id))
        ]
        return AuditTrail(workflow_id=workflow_id, entries=entries)
