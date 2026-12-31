"""Capacity-aware allocation of simulated logical resources."""

from lco.core.scheduler_models import (
    ResourceAssignment,
    ResourceRequest,
    ResourceStatus,
    ResourceType,
)

from .resource_locks import ResourceLockManager


class ResourceAllocator:
    def __init__(
        self,
        locks: ResourceLockManager | None = None,
        capacities: dict[ResourceType, int] | None = None,
    ) -> None:
        self.locks = locks or ResourceLockManager()
        self.capacities = capacities or {
            resource: (0 if resource is ResourceType.NETWORK_ACCESS else 1)
            for resource in ResourceType
        }
        self.assignments: dict[str, ResourceAssignment] = {}

    def assign(self, request: ResourceRequest) -> ResourceAssignment | None:
        if not request.required_resources <= set(self.capacities):
            return None
        if any(
            self._used(resource) >= self.capacities[resource]
            for resource in request.required_resources
        ):
            return None
        assignment = ResourceAssignment(
            request_id=request.request_id,
            task_id=request.task_id,
            resources=set(request.required_resources),
            exclusive=bool(request.exclusive_resources),
        )
        self.assignments[assignment.assignment_id] = assignment
        return assignment

    def release_assignment(self, assignment_id: str) -> bool:
        assignment = self.assignments.get(assignment_id)
        if assignment is None or assignment.status is ResourceStatus.RELEASED:
            return False
        assignment.status = ResourceStatus.RELEASED
        self.locks.release(assignment.task_id)
        return True

    def allocate(self, task_id: str, resources: set[ResourceType]) -> bool:
        request = ResourceRequest(task_id=task_id, required_resources=resources)
        assignment = self.assign(request)
        if assignment is None:
            return False
        if self.locks.acquire(task_id, resources):
            return True
        assignment.status = ResourceStatus.RELEASED
        return False

    def release(self, task_id: str) -> set[ResourceType]:
        for assignment in self.assignments.values():
            if assignment.task_id == task_id and assignment.status is ResourceStatus.ACTIVE:
                assignment.status = ResourceStatus.RELEASED
        return self.locks.release(task_id)

    def _used(self, resource: ResourceType) -> int:
        return sum(
            resource in assignment.resources and assignment.status is ResourceStatus.ACTIVE
            for assignment in self.assignments.values()
        )
