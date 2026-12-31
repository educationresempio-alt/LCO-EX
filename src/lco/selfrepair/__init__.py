"""Verified self-repair and experience learning primitives."""

from .core import (
    DiagnosticBundle,
    ErrorCategory,
    ErrorEvent,
    ExperienceKB,
    ExperienceRecord,
    ExperienceStatus,
    PatchApplier,
    RepairOutcome,
    RepairProposal,
    SelfRepairEngine,
    StructuredPatch,
    fingerprint_error,
    redact_text,
)
from .developer import DeveloperRepairAdapter

__all__ = [
    "DiagnosticBundle",
    "ErrorCategory",
    "ErrorEvent",
    "ExperienceKB",
    "ExperienceRecord",
    "ExperienceStatus",
    "PatchApplier",
    "RepairOutcome",
    "RepairProposal",
    "SelfRepairEngine",
    "StructuredPatch",
    "fingerprint_error",
    "redact_text",
    "DeveloperRepairAdapter",
]
