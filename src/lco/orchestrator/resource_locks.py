"""Small in-process resource lock registry used by the scheduler allocator."""
from __future__ import annotations

from lco.core.scheduler_models import ResourceType


class ResourceLockManager:
    def __init__(self) -> None:
        self._owners: dict[ResourceType, str] = {}

    def acquire(self, task_id: str, resources: set[ResourceType]) -> bool:
        if any(resource in self._owners and self._owners[resource] != task_id for resource in resources):
            return False
        for resource in resources:
            self._owners[resource] = task_id
        return True

    def release(self, task_id: str) -> set[ResourceType]:
        released = {resource for resource, owner in self._owners.items() if owner == task_id}
        for resource in released:
            self._owners.pop(resource, None)
        return released
