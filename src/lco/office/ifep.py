"""Preview-only IFEP/SURF capability for LCO Office Agent.

This module contains no browser login, network write or import of SURF code. It
only prepares a local, auditable operation description.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .documents import file_hash


@dataclass(frozen=True)
class IfepSurfPreview:
    mode: str = "PREVIEW / VERIFY ONLY"
    real_enabled: bool = False

    def prepare(self, *, operation: str, sources: list[str] | tuple[str, ...], workspace: str | Path) -> dict[str, Any]:
        root = Path(workspace).expanduser().resolve()
        files: list[dict[str, str]] = []
        for value in sources:
            path = (root / value if not Path(value).is_absolute() else Path(value)).resolve()
            if path != root and root not in path.parents:
                raise ValueError("percorso IFEP fuori workspace autorizzato")
            if path.is_file():
                files.append({"path": str(path), "sha256": file_hash(path)})
        return {"capability": "office_ifep_surf", "mode": self.mode, "real_enabled": self.real_enabled, "operation": operation, "sources": files, "proposed_action": "preparazione soltanto", "surf_writes": 0, "human_gate": "REAL_ACTION"}


__all__ = ["IfepSurfPreview"]
