"""Constrained artifact registry for workflow outputs."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4


@dataclass(frozen=True)
class ArtifactRecord:
    artifact_id: str
    run_id: str
    workflow_id: str
    type: str
    name: str
    path: str
    created_at: str
    hash: str
    size: int
    source_step: str
    verified: bool
    metadata: dict[str, Any]

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class ArtifactManager:
    """Stores hashes and metadata; it never opens paths outside ``root``."""

    def __init__(self, root: str | Path, *, manifest_name: str = "artifacts.json", allowed_roots: tuple[str | Path, ...] = ()) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self.root / manifest_name
        self.allowed_roots = (self.root, *(Path(item).resolve() for item in allowed_roots))

    def _safe(self, value: str | Path) -> Path:
        candidate = Path(value)
        target = (self.root / candidate if not candidate.is_absolute() else candidate).resolve()
        if not any(target == root or root in target.parents for root in self.allowed_roots):
            raise ValueError(f"artifact path outside workspace: {target}")
        return target

    def _load(self) -> list[ArtifactRecord]:
        try:
            raw = json.loads(self.manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        records = raw.get("artifacts", []) if isinstance(raw, dict) else []
        return [ArtifactRecord(**item) for item in records if isinstance(item, dict)]

    def _save(self, records: list[ArtifactRecord]) -> None:
        payload = json.dumps({"schema": "lco.artifacts.v1", "artifacts": [item.as_dict() for item in records]}, ensure_ascii=False, indent=2, sort_keys=True)
        fd, temp_name = tempfile.mkstemp(prefix=f".{self.manifest.name}-", suffix=".tmp", dir=str(self.manifest.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            Path(temp_name).replace(self.manifest)
        finally:
            try:
                Path(temp_name).unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _hash(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _type(path: Path) -> str:
        return path.suffix.casefold().lstrip(".") or "file"

    def register(self, path: str | Path, *, run_id: str, workflow_id: str, source_step: str, artifact_type: str | None = None, metadata: dict[str, Any] | None = None, verified: bool = True) -> ArtifactRecord:
        target = self._safe(path)
        if not target.is_file():
            raise FileNotFoundError(target)
        record = ArtifactRecord(
            artifact_id=f"artifact-{uuid4().hex}",
            run_id=run_id,
            workflow_id=workflow_id,
            type=artifact_type or self._type(target),
            name=target.name,
            path=str(target),
            created_at=datetime.now(UTC).isoformat(),
            hash=self._hash(target),
            size=target.stat().st_size,
            source_step=source_step,
            verified=verified,
            metadata=dict(metadata or {}),
        )
        records = [item for item in self._load() if item.path != record.path or item.run_id != run_id]
        records.append(record)
        self._save(records)
        return record

    def list(self, *, run_id: str | None = None) -> tuple[ArtifactRecord, ...]:
        records = self._load()
        return tuple(item for item in records if run_id is None or item.run_id == run_id)

    def verify(self, artifact_id: str) -> bool:
        for record in self._load():
            if record.artifact_id == artifact_id:
                target = self._safe(record.path)
                return target.is_file() and target.stat().st_size == record.size and self._hash(target) == record.hash
        raise KeyError(artifact_id)

    def path_for(self, artifact_id: str) -> Path:
        for record in self._load():
            if record.artifact_id == artifact_id:
                return self._safe(record.path)
        raise KeyError(artifact_id)


__all__ = ["ArtifactManager", "ArtifactRecord"]
