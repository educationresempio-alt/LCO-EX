"""Serializable scheduler, logical resource, lock and dispatch models."""

from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import Field

from .graph_models import GraphPriority
from .models import LCOModel, utc_now


class SchedulerState(StrEnum):
    CREATED = "CREATED"
    INITIALIZED = "INITIALIZED"
    READY = "READY"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    WAITING_RESOURCE = "WAITING_RESOURCE"
    WAITING_TASK = "WAITING_TASK"
    STOPPED = "STOPPED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class SchedulingPolicy(StrEnum):
    FIFO = "FIFO"
    PRIORITY = "PRIORITY"
    CRITICAL_PATH = "CRITICAL_PATH"
    FAIR = "FAIR"
    MANUAL = "MANUAL"


class AgingStrategy(StrEnum):
    DISABLED = "DISABLED"
    LINEAR = "LINEAR"
    STEPPED = "STEPPED"


class ResourceType(StrEnum):
    CPU_SLOT = "CPU_SLOT"
    AI_PROVIDER = "AI_PROVIDER"
    FILESYSTEM = "FILESYSTEM"  # compatibility alias used by the initial scheduler
    FILESYSTEM_READ = "FILESYSTEM_READ"
    FILESYSTEM_WRITE = "FILESYSTEM_WRITE"
    TEST_RUNNER = "TEST_RUNNER"
    GIT_WORKSPACE = "GIT_WORKSPACE"
    NETWORK_ACCESS = "NETWORK_ACCESS"
    USER_APPROVAL = "USER_APPROVAL"


class LockMode(StrEnum):
    SHARED = "SHARED"
    EXCLUSIVE = "EXCLUSIVE"


class ResourceStatus(StrEnum):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


class DispatchStatus(StrEnum):
    PREPARED = "PREPARED"
    REJECTED = "REJECTED"


class QueueEntry(LCOModel):
    task_id: str = ""
    node_id: str
    workflow_id: str = ""
    priority: GraphPriority
    critical_path_rank: int = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)
    enqueued_at: datetime = Field(default_factory=utc_now)
    waiting_since: datetime = Field(default_factory=utc_now)
    estimated_duration: float = Field(default=0, ge=0)
    required_resources: set[ResourceType] = Field(default_factory=lambda: {ResourceType.CPU_SLOT})
    metadata: dict[str, Any] = Field(default_factory=dict)
    sequence: int = Field(default=0, ge=0)
    on_critical_path: bool = False
    resources: set[ResourceType] = Field(default_factory=lambda: {ResourceType.CPU_SLOT})


class QueueMetrics(LCOModel):
    current_size: int = Field(default=0, ge=0)
    max_size: int = Field(default=0, ge=0)
    enqueue_count: int = Field(default=0, ge=0)
    dequeue_count: int = Field(default=0, ge=0)
    reorder_count: int = Field(default=0, ge=0)
    average_wait_seconds: float = Field(default=0, ge=0)
    max_wait_seconds: float = Field(default=0, ge=0)
    starvation_prevention_count: int = Field(default=0, ge=0)
    rejected_entry_count: int = Field(default=0, ge=0)
    queued_count: int = Field(default=0, ge=0)
    dequeued_count: int = Field(default=0, ge=0)
    dispatched_count: int = Field(default=0, ge=0)
    completed_count: int = Field(default=0, ge=0)
    peak_queue_size: int = Field(default=0, ge=0)
    allocation_failures: int = Field(default=0, ge=0)


class QueueSnapshot(LCOModel):
    snapshot_id: str = Field(default_factory=lambda: str(uuid4()))
    scheduler_id: str = ""
    created_at: datetime = Field(default_factory=utc_now)
    policy: SchedulingPolicy
    ordered_entries: list[QueueEntry] = Field(default_factory=list)
    queue_size: int = Field(default=0, ge=0)
    waiting_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    checksum: str = ""
    entries: list[QueueEntry] = Field(default_factory=list)
    metrics: QueueMetrics = Field(default_factory=QueueMetrics)


class ResourceRequest(LCOModel):
    request_id: str = Field(default_factory=lambda: str(uuid4()))
    task_id: str
    required_resources: set[ResourceType]
    optional_resources: set[ResourceType] = Field(default_factory=set)
    exclusive_resources: set[ResourceType] = Field(default_factory=set)
    quantity: int = Field(default=1, ge=1)
    timeout_seconds: float = Field(default=0, ge=0)
    created_at: datetime = Field(default_factory=utc_now)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResourceAssignment(LCOModel):
    assignment_id: str = Field(default_factory=lambda: str(uuid4()))
    request_id: str
    task_id: str
    resources: set[ResourceType]
    allocated_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None
    exclusive: bool = False
    status: ResourceStatus = ResourceStatus.ACTIVE
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResourceLock(LCOModel):
    lock_id: str = Field(default_factory=lambda: str(uuid4()))
    resource_type: ResourceType
    resource_key: str
    owner_task_id: str
    lock_mode: LockMode
    acquired_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime | None = None
    status: ResourceStatus = ResourceStatus.ACTIVE
    metadata: dict[str, Any] = Field(default_factory=dict)


class SchedulingDecision(LCOModel):
    decision_id: str = Field(default_factory=lambda: str(uuid4()))
    scheduler_id: str
    workflow_id: str
    plan_id: str
    node_id: str
    task_id: str
    selected: bool
    policy: SchedulingPolicy
    reason: str
    priority: GraphPriority
    queue_position: int = Field(ge=0)
    required_resources: set[ResourceType] = Field(default_factory=set)
    assigned_resources: set[ResourceType] = Field(default_factory=set)
    blocking_reason: str = ""
    timestamp: datetime = Field(default_factory=utc_now)
    correlation_id: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class DispatchRequest(LCOModel):
    dispatch_id: str = Field(default_factory=lambda: str(uuid4()))
    scheduler_id: str
    workflow_id: str
    plan_id: str
    task_id: str
    node_id: str
    decision_id: str
    resource_assignment_id: str
    lock_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    correlation_id: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)


class DispatchContext(LCOModel):
    workflow_id: str
    node_id: str
    task_id: str
    correlation_id: str
    resources: set[ResourceType]
    metadata: dict[str, Any] = Field(default_factory=dict)


class DispatchResult(LCOModel):
    dispatch_id: str = Field(default_factory=lambda: str(uuid4()))
    accepted: bool
    status: DispatchStatus = DispatchStatus.PREPARED
    reason: str = ""
    dispatched_at: datetime = Field(default_factory=utc_now)
    target_executor: str = "SIMULATED_EXECUTOR"
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    context: DispatchContext | None = None
    output: dict[str, Any] = Field(default_factory=dict)


class SchedulerStatistics(LCOModel):
    scheduling_cycle_count: int = Field(default=0, ge=0)
    successful_decision_count: int = Field(default=0, ge=0)
    rejected_decision_count: int = Field(default=0, ge=0)
    dispatch_count: int = Field(default=0, ge=0)
    resource_wait_count: int = Field(default=0, ge=0)
    lock_conflict_count: int = Field(default=0, ge=0)
    starvation_event_count: int = Field(default=0, ge=0)
    average_decision_ms: float = Field(default=0, ge=0)
    maximum_decision_ms: float = Field(default=0, ge=0)
