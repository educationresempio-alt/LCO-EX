"""Governed REAL-action execution for LCO.

The package is deliberately separate from the vertical workflows.  A vertical
can prepare an action, but only :class:`RealActionManager` may approve, freeze,
execute and verify it.
"""

from .models import (
    ActionEvent,
    ActionPlan,
    ActionRecord,
    ApprovalBinding,
    CheckpointRecord,
    DryRunResult,
    PreflightResult,
    RealActionStatus,
)
from .manager import RealActionError, RealActionManager
from .browser import BrowserSafeActionHarness

__all__ = [
    "ActionEvent",
    "ActionPlan",
    "ActionRecord",
    "ApprovalBinding",
    "CheckpointRecord",
    "DryRunResult",
    "PreflightResult",
    "RealActionStatus",
    "RealActionError",
    "RealActionManager",
    "BrowserSafeActionHarness",
]
