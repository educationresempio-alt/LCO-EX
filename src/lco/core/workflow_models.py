# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dynamic_replanner.py.

from enum import StrEnum

class WorkflowTaskStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
