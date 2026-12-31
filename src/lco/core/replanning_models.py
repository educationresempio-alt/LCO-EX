# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dynamic_replanner.py and change-detector imports.

from enum import StrEnum
from pydantic import Field
from .models import LCOModel

class ReplanningPolicy(StrEnum): NEVER='NEVER'; MANUAL='MANUAL'; ON_FAILURE='ON_FAILURE'; ON_PRIORITY_CHANGE='ON_PRIORITY_CHANGE'; ALWAYS='ALWAYS'
class ReplanningTrigger(StrEnum): TASK_FAILED='TASK_FAILED'; PRIORITY_CHANGED='PRIORITY_CHANGED'; STRUCTURE_CHANGED='STRUCTURE_CHANGED'; POLICY_CHANGED='POLICY_CHANGED'
class NodeModification(LCOModel): node_id: str; changed_fields: list[str]=Field(default_factory=list); previous_priority: str = ""; updated_priority: str = ""
class WorkflowDiff(LCOModel):
    added_tasks:list[str]=Field(default_factory=list)
    removed_tasks:list[str]=Field(default_factory=list)
    modified_tasks:list[NodeModification]=Field(default_factory=list)
    added_dependencies:list[str]=Field(default_factory=list)
    removed_dependencies:list[str]=Field(default_factory=list)
    modified_dependencies:list[str]=Field(default_factory=list)
    @property
    def has_changes(self): return bool(self.added_tasks or self.removed_tasks or self.modified_tasks or self.added_dependencies or self.removed_dependencies or self.modified_dependencies)
