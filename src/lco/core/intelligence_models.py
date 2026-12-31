"""Repository Intelligence Core models for safe local repository snapshots."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import Field, field_validator

from .models import LCOModel, utc_now


class RepositoryFileCategory(StrEnum):
    SOURCE = "SOURCE"
    TEST = "TEST"
    DOCUMENTATION = "DOCUMENTATION"
    CONFIGURATION = "CONFIGURATION"
    SCRIPTS = "SCRIPTS"
    ASSETS = "ASSETS"
    GENERATED = "GENERATED"
    IGNORED = "IGNORED"


class ScanState(StrEnum):
    CREATED = "CREATED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class ScanPolicy(LCOModel):
    ignored_directories: frozenset[str] = frozenset(
        {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
    )
    ignored_file_names: frozenset[str] = frozenset({".env"})
    ignored_suffixes: frozenset[str] = frozenset({".pyc", ".pyo", ".log"})
    generated_directories: frozenset[str] = frozenset({"build", "dist", "htmlcov"})
    maximum_file_bytes: int = Field(default=5_000_000, ge=1)
    include_hidden_files: bool = False


class RepositoryContext(LCOModel):
    repository_id: str = Field(default_factory=lambda: str(uuid4()))
    root_path: Path
    name: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class RepositoryFile(LCOModel):
    relative_path: str
    category: RepositoryFileCategory
    language: str | None = None
    size_bytes: int = Field(ge=0)
    modified_ns: int = Field(ge=0)
    checksum: str | None = None
    ignored_reason: str | None = None


class RepositoryIndex(LCOModel):
    repository_id: str
    root_path: Path
    files: list[RepositoryFile] = Field(default_factory=list)
    directories: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)


class RepositorySnapshot(LCOModel):
    repository_id: str
    root_path: Path
    timestamp: datetime = Field(default_factory=utc_now)
    checksum: str
    file_count: int = Field(ge=0)
    directory_count: int = Field(ge=0)
    language_summary: dict[str, int] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RepositoryStatistics(LCOModel):
    scanned_files: int = 0
    scanned_directories: int = 0
    detected_languages: dict[str, int] = Field(default_factory=dict)
    ignored_files: int = 0
    scan_duration_ms: float = Field(default=0, ge=0)
    snapshot_count: int = 0


class ScanSession(LCOModel):
    scan_id: str = Field(default_factory=lambda: str(uuid4()))
    repository_id: str
    started_at: datetime = Field(default_factory=utc_now)
    completed_at: datetime | None = None
    state: ScanState = ScanState.CREATED
    errors: list[str] = Field(default_factory=list)


class RepositoryReport(LCOModel):
    scan_id: str
    repository: RepositoryContext
    index: RepositoryIndex
    snapshot: RepositorySnapshot
    statistics: RepositoryStatistics
    warnings: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)

    @field_validator("warnings")
    @classmethod
    def warnings_are_nonblank(cls, value: list[str]) -> list[str]:
        if any(not warning.strip() for warning in value):
            raise ValueError("repository warnings must not be blank")
        return value
