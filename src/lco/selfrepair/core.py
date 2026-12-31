"""Safe, evidence-driven self-repair primitives.

The module deliberately accepts only structured patches.  Model prose is never
interpreted as code, and every automatic experience must be VERIFIED before it
can be reused.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import traceback
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest().upper()


def _sha256_text(value: str) -> str:
    return _sha256_bytes(value.encode("utf-8", errors="replace"))


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


_SECRET_PATTERNS = (
    re.compile(r"(?i)(api[_-]?key|token|password|secret|authorization)\s*[:=]\s*[^\s,;]+"),
    re.compile(r"(?i)bearer\s+[a-z0-9._~+/=-]+"),
    re.compile(r"(?i)(cookie|session)\s*[:=]\s*[^\s,;]+"),
)


def redact_text(value: str, *, max_length: int = 12_000) -> str:
    redacted = value
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(lambda match: f"{match.group(0).split(':', 1)[0].split('=', 1)[0]}=[REDACTED]", redacted)
    return redacted[:max_length]


def _normalize_message(value: str) -> str:
    value = redact_text(value).casefold()
    value = re.sub(r"[0-9a-f]{8,}", "<hex>", value)
    value = re.sub(r"\b\d+\b", "<num>", value)
    value = re.sub(r"[\s\n\r]+", " ", value).strip()
    return value


def fingerprint_error(category: str, error_type: str, message: str, stack: str = "") -> str:
    normalized = "|".join((category.strip().upper(), error_type.strip(), _normalize_message(message), _normalize_message(stack)[:500]))
    return _sha256_text(normalized)[:32]


class ErrorCategory(StrEnum):
    TOOL_FAILURE = "TOOL_FAILURE"
    PROVIDER_FAILURE = "PROVIDER_FAILURE"
    MODEL_FAILURE = "MODEL_FAILURE"
    FILESYSTEM_FAILURE = "FILESYSTEM_FAILURE"
    PARSER_FAILURE = "PARSER_FAILURE"
    BROWSER_FAILURE = "BROWSER_FAILURE"
    DESKTOP_FAILURE = "DESKTOP_FAILURE"
    CODE_FAILURE = "CODE_FAILURE"
    TEST_FAILURE = "TEST_FAILURE"
    VALIDATION_FAILURE = "VALIDATION_FAILURE"
    STATE_FAILURE = "STATE_FAILURE"
    NETWORK_FAILURE = "NETWORK_FAILURE"
    SITE_STRUCTURE_CHANGE = "SITE_STRUCTURE_CHANGE"
    RATE_LIMIT = "RATE_LIMIT"
    AUTH_REQUIRED = "AUTH_REQUIRED"
    UNKNOWN = "UNKNOWN"


class ExperienceStatus(StrEnum):
    CANDIDATE = "CANDIDATE"
    TESTING = "TESTING"
    VERIFIED = "VERIFIED"
    DEGRADED = "DEGRADED"
    INVALID = "INVALID"
    SUPERSEDED = "SUPERSEDED"


@dataclass
class ErrorEvent:
    error_id: str = field(default_factory=lambda: _id("error"))
    run_id: str = ""
    task_id: str = ""
    agent_id: str = ""
    workflow_id: str = ""
    step_id: str = ""
    timestamp: str = field(default_factory=_now)
    category: str = ErrorCategory.UNKNOWN.value
    error_type: str = "Exception"
    normalized_signature: str = ""
    redacted_message: str = ""
    stack_fingerprint: str = ""
    tool: str = ""
    provider: str = ""
    model: str = ""
    target: str = ""
    file_context: tuple[str, ...] = ()
    environment_fingerprint: str = ""
    input_fingerprint: str = ""
    evidence_paths: tuple[str, ...] = ()
    artifact_paths: tuple[str, ...] = ()
    retry_count: int = 0
    strategy_history: tuple[str, ...] = ()
    severity: str = "ERROR"
    recoverability: str = "UNKNOWN"
    human_gate_required: bool = False
    status: str = "OPEN"

    @classmethod
    def from_exception(cls, exc: BaseException, *, category: str = ErrorCategory.UNKNOWN.value, **context: Any) -> "ErrorEvent":
        stack = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        message = redact_text(str(exc))
        signature = fingerprint_error(category, type(exc).__name__, message, stack)
        return cls(
            category=str(category),
            error_type=type(exc).__name__,
            normalized_signature=signature,
            redacted_message=message,
            stack_fingerprint=_sha256_text(stack)[:32],
            run_id=str(context.get("run_id", "")),
            task_id=str(context.get("task_id", "")),
            agent_id=str(context.get("agent_id", "")),
            workflow_id=str(context.get("workflow_id", "")),
            step_id=str(context.get("step_id", "")),
            tool=str(context.get("tool", "")),
            provider=str(context.get("provider", "")),
            model=str(context.get("model", "")),
            target=str(context.get("target", "")),
            file_context=tuple(str(item) for item in context.get("file_context", ())),
            environment_fingerprint=str(context.get("environment_fingerprint", "")),
            input_fingerprint=str(context.get("input_fingerprint", "")),
            evidence_paths=tuple(str(item) for item in context.get("evidence_paths", ())),
            severity=str(context.get("severity", "ERROR")),
            recoverability=str(context.get("recoverability", "UNKNOWN")),
            human_gate_required=bool(context.get("human_gate_required", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self) | {"file_context": list(self.file_context), "evidence_paths": list(self.evidence_paths), "artifact_paths": list(self.artifact_paths), "strategy_history": list(self.strategy_history)}


@dataclass
class StructuredPatch:
    file_path: str
    old_string: str
    new_string: str
    operation_type: str = "replace_exact"
    expected_sha256_before: str = ""
    expected_sha256_after: str = ""

    def canonical(self) -> dict[str, str]:
        return {"file_path": self.file_path, "old_string": self.old_string, "new_string": self.new_string, "operation_type": self.operation_type, "expected_sha256_before": self.expected_sha256_before, "expected_sha256_after": self.expected_sha256_after}

    @property
    def patch_hash(self) -> str:
        return _sha256_text(json.dumps(self.canonical(), ensure_ascii=False, sort_keys=True))


@dataclass
class RepairProposal:
    proposal_id: str = field(default_factory=lambda: _id("proposal"))
    error_id: str = ""
    root_cause: str = ""
    confidence: float = 0.0
    files_to_read: tuple[str, ...] = ()
    files_to_modify: tuple[str, ...] = ()
    operation_type: str = "structured_edit"
    structured_patch: StructuredPatch | None = None
    tests_to_run: tuple[str, ...] = ()
    expected_effect: str = ""
    risks: tuple[str, ...] = ()
    rollback_plan: str = ""
    requires_human_gate: bool = True
    rationale_summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["structured_patch"] = self.structured_patch.canonical() if self.structured_patch else None
        for key in ("files_to_read", "files_to_modify", "tests_to_run", "risks"):
            payload[key] = list(payload[key])
        return payload


@dataclass
class DiagnosticBundle:
    bundle_id: str = field(default_factory=lambda: _id("diagnostic"))
    task_original: str = ""
    error: ErrorEvent | None = None
    evidence_paths: tuple[str, ...] = ()
    stack_trace: str = ""
    files_involved: tuple[str, ...] = ()
    diff_summary: str = ""
    redacted_config: dict[str, Any] = field(default_factory=dict)
    tool_state: dict[str, Any] = field(default_factory=dict)
    test_failure: str = ""
    recent_actions: tuple[str, ...] = ()
    checkpoint: str = ""
    environment_fingerprint: str = ""
    candidate_root_causes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"bundle_id": self.bundle_id, "task_original": redact_text(self.task_original), "error": self.error.to_dict() if self.error else None, "evidence_paths": list(self.evidence_paths), "stack_trace": redact_text(self.stack_trace), "files_involved": list(self.files_involved), "diff_summary": redact_text(self.diff_summary), "redacted_config": self.redacted_config, "tool_state": self.tool_state, "test_failure": redact_text(self.test_failure), "recent_actions": list(self.recent_actions), "checkpoint": self.checkpoint, "environment_fingerprint": self.environment_fingerprint, "candidate_root_causes": list(self.candidate_root_causes)}

    def prompt(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, indent=2)


@dataclass
class ExperienceRecord:
    experience_id: str = field(default_factory=lambda: _id("experience"))
    error_signature: str = ""
    title: str = ""
    description: str = ""
    root_cause: str = ""
    solution_type: str = "structured_edit"
    solution_summary: str = ""
    patch_reference: str = ""
    applicability_conditions: dict[str, str] = field(default_factory=dict)
    environment_constraints: dict[str, str] = field(default_factory=dict)
    component_versions: dict[str, str] = field(default_factory=dict)
    site_constraints: dict[str, str] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    last_verified_at: str = ""
    verification_count: int = 0
    success_count: int = 0
    failure_count: int = 0
    confidence: float = 0.0
    status: str = ExperienceStatus.CANDIDATE.value
    supersedes: str = ""
    superseded_by: str = ""
    invalidation_reason: str = ""
    tests_required: tuple[str, ...] = ()
    golden_required: tuple[str, ...] = ()
    rollback_reference: str = ""
    patch: StructuredPatch | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["tests_required"] = list(self.tests_required)
        payload["golden_required"] = list(self.golden_required)
        payload["patch"] = self.patch.canonical() if self.patch else None
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ExperienceRecord":
        patch_payload = payload.get("patch")
        patch = StructuredPatch(**patch_payload) if isinstance(patch_payload, dict) else None
        values = dict(payload)
        values["patch"] = patch
        values["tests_required"] = tuple(str(item) for item in payload.get("tests_required", ()))
        values["golden_required"] = tuple(str(item) for item in payload.get("golden_required", ()))
        return cls(**{key: value for key, value in values.items() if key in cls.__dataclass_fields__})


class ExperienceKB:
    """Persistent KB with atomic writes and VERIFIED-only retrieval."""

    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.corrupted = False
        self._records: dict[str, ExperienceRecord] = {}
        self._load()

    def _load(self) -> None:
        with self._lock:
            source = self.path
            if not source.is_file() and self.path.with_suffix(self.path.suffix + ".bak").is_file():
                source = self.path.with_suffix(self.path.suffix + ".bak")
            if not source.is_file():
                return
            try:
                payload = json.loads(source.read_text(encoding="utf-8"))
                self._records = {item["experience_id"]: ExperienceRecord.from_dict(item) for item in payload.get("experiences", []) if isinstance(item, dict) and item.get("experience_id")}
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                self.corrupted = True
                self._records = {}

    def _save(self) -> None:
        payload = {"version": 1, "updated_at": _now(), "experiences": [record.to_dict() for record in self._records.values()]}
        encoded = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        if self.path.is_file():
            shutil.copy2(self.path, self.path.with_suffix(self.path.suffix + ".bak"))
        temporary.write_bytes(encoded)
        os.replace(temporary, self.path)
        self.path.with_suffix(self.path.suffix + ".sha256").write_text(_sha256_bytes(encoded), encoding="ascii")

    def add(self, record: ExperienceRecord) -> ExperienceRecord:
        with self._lock:
            self._records[record.experience_id] = record
            self._save()
        return record

    def get(self, experience_id: str) -> ExperienceRecord | None:
        return self._records.get(experience_id)

    def retrieve(self, error: ErrorEvent, *, environment: Mapping[str, str] | None = None) -> list[ExperienceRecord]:
        environment = environment or {}
        matches: list[ExperienceRecord] = []
        for record in self._records.values():
            if record.status != ExperienceStatus.VERIFIED.value or record.error_signature != error.normalized_signature:
                continue
            if any(environment.get(key) != value for key, value in record.environment_constraints.items()):
                continue
            matches.append(record)
        return sorted(matches, key=lambda item: (item.confidence, item.success_count, item.last_verified_at), reverse=True)

    def promote_verified(self, experience_id: str, *, evidence_paths: Iterable[str] = (), tests_passed: bool = True, regression_passed: bool = True) -> ExperienceRecord:
        record = self._records[experience_id]
        if not tests_passed or not regression_passed:
            record.status = ExperienceStatus.DEGRADED.value
            record.invalidation_reason = "verification or regression gate failed"
        else:
            record.status = ExperienceStatus.VERIFIED.value
            record.verification_count += 1
            record.success_count += 1
            record.last_verified_at = _now()
            record.confidence = min(1.0, max(record.confidence, 0.5) + 0.1)
            record.rollback_reference = ";".join(str(item) for item in evidence_paths)
        self._save()
        return record

    def record_result(self, experience_id: str, *, success: bool) -> ExperienceRecord:
        record = self._records[experience_id]
        if success:
            record.success_count += 1
        else:
            record.failure_count += 1
            if record.status == ExperienceStatus.VERIFIED.value and record.failure_count > record.success_count:
                record.status = ExperienceStatus.DEGRADED.value
                record.invalidation_reason = "observed failures exceed successes"
        record.confidence = min(1.0, max(0.0, (record.success_count + 1) / (record.success_count + record.failure_count + 2)))
        self._save()
        return record

    def invalidate(self, experience_id: str, reason: str) -> ExperienceRecord:
        record = self._records[experience_id]
        record.status = ExperienceStatus.INVALID.value
        record.invalidation_reason = redact_text(reason, max_length=500)
        self._save()
        return record

    def records(self) -> tuple[ExperienceRecord, ...]:
        return tuple(self._records.values())


class PatchApplier:
    """Apply exact structured edits within a workspace and support rollback."""

    def __init__(self, workspace: str | Path, *, protected_paths: Iterable[str | Path] = ()):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.protected_paths = tuple(Path(item).expanduser().resolve() for item in protected_paths)
        external = os.environ.get("LCO_IFEP_ROOT", "").strip()
        if external and Path(external).is_absolute():
            self.protected_paths += (Path(external).resolve(),)
        self.backup_dir = self.workspace / ".selfrepair-backups"
        self.backup_dir.mkdir(exist_ok=True)
        self._backups: dict[str, Path] = {}

    def resolve_authorized(self, file_path: str | Path) -> Path:
        candidate = Path(file_path)
        if candidate.is_symlink():
            raise PermissionError("symlink target is not editable")
        target = (self.workspace / candidate if not candidate.is_absolute() else candidate).resolve()
        try:
            target.relative_to(self.workspace)
        except ValueError as exc:
            raise PermissionError("path outside workspace") from exc
        if any(part.casefold() == "surf-agent" for part in target.parts):
            raise PermissionError("protected path is not editable")
        if any(target == protected or protected in target.parents for protected in self.protected_paths):
            raise PermissionError("protected path is not editable")
        return target

    def apply(self, patch: StructuredPatch, *, operation_id: str = "") -> dict[str, Any]:
        target = self.resolve_authorized(patch.file_path)
        if not target.is_file():
            raise FileNotFoundError(str(target))
        before_bytes = target.read_bytes()
        before_hash = _sha256_bytes(before_bytes)
        if patch.expected_sha256_before and patch.expected_sha256_before.upper() != before_hash:
            raise ValueError("input hash mismatch")
        current = before_bytes.decode("utf-8")
        if current.count(patch.old_string) != 1:
            raise ValueError("old_string must match exactly one occurrence")
        backup = self.backup_dir / f"{operation_id or _id('patch')}.bak"
        backup.write_bytes(before_bytes)
        (self.backup_dir / f"{operation_id or backup.stem}.target").write_text(str(target), encoding="utf-8")
        replacement = current.replace(patch.old_string, patch.new_string, 1).encode("utf-8")
        temporary_fd, temporary_name = tempfile.mkstemp(prefix=".selfrepair-", dir=self.workspace)
        os.close(temporary_fd)
        temporary = Path(temporary_name)
        try:
            temporary.write_bytes(replacement)
            os.replace(temporary, target)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
        after_hash = hash_file(target)
        if patch.expected_sha256_after and patch.expected_sha256_after.upper() != after_hash:
            self.rollback(operation_id or backup.stem)
            raise ValueError("post-edit hash mismatch")
        self._backups[operation_id or backup.stem] = backup
        return {"status": "APPLIED", "path": str(target), "before_sha256": before_hash, "after_sha256": after_hash, "backup": str(backup), "patch_hash": patch.patch_hash}

    def rollback(self, operation_id: str) -> dict[str, Any]:
        backup = self._backups.get(operation_id) or (self.backup_dir / f"{operation_id}.bak")
        if not backup.is_file():
            raise FileNotFoundError(f"rollback backup not found: {operation_id}")
        target_name = operation_id
        metadata_target = self.backup_dir / f"{operation_id}.target"
        if metadata_target.is_file():
            target_name = metadata_target.read_text(encoding="utf-8")
        target = self.resolve_authorized(target_name)
        shutil.copy2(backup, target)
        return {"status": "ROLLED_BACK", "path": str(target), "sha256": hash_file(target)}


@dataclass
class RepairOutcome:
    status: str
    error_id: str
    proposal_id: str = ""
    experience_id: str = ""
    applied: bool = False
    verified: bool = False
    rolled_back: bool = False
    reason: str = ""
    evidence: tuple[str, ...] = ()


class SelfRepairEngine:
    """Coordinates diagnostic events, verified experience reuse and repair gates."""

    def __init__(self, workspace: str | Path, experience_path: str | Path, *, max_attempts: int = 3):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.kb = ExperienceKB(experience_path)
        self.applier = PatchApplier(self.workspace)
        self.max_attempts = max(1, max_attempts)
        self.attempts = 0
        self.error_log = self.workspace / ".selfrepair-errors.jsonl"

    def record_error(self, exc: BaseException, *, category: str = ErrorCategory.UNKNOWN.value, **context: Any) -> ErrorEvent:
        event = ErrorEvent.from_exception(exc, category=category, **context)
        with self.error_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True) + "\n")
        return event

    def diagnostic_bundle(self, task: str, error: ErrorEvent, *, evidence_paths: Iterable[str] = (), files: Iterable[str] = (), test_failure: str = "", recent_actions: Iterable[str] = ()) -> DiagnosticBundle:
        return DiagnosticBundle(task_original=task, error=error, evidence_paths=tuple(evidence_paths), files_involved=tuple(files), test_failure=test_failure, recent_actions=tuple(recent_actions), environment_fingerprint=_sha256_text(f"{os.name}|{os.environ.get('PROCESSOR_ARCHITECTURE', '')}")[:32])

    def propose_experience(self, error: ErrorEvent, patch: StructuredPatch, *, title: str, root_cause: str, tests: Iterable[str] = ()) -> ExperienceRecord:
        record = ExperienceRecord(error_signature=error.normalized_signature, title=title, description=title, root_cause=redact_text(root_cause), solution_summary="exact structured patch", patch_reference=patch.patch_hash, tests_required=tuple(tests), patch=patch)
        return self.kb.add(record)

    def apply_proposal(self, error: ErrorEvent, proposal: RepairProposal, *, verifier: Callable[[], bool], regression: Callable[[], bool], experience: ExperienceRecord | None = None) -> RepairOutcome:
        if self.attempts >= self.max_attempts:
            return RepairOutcome("SAFE_ABORT", error.error_id, proposal.proposal_id, reason="repair budget exhausted")
        if proposal.error_id and proposal.error_id != error.error_id:
            return RepairOutcome("REJECTED", error.error_id, proposal.proposal_id, reason="proposal error mismatch")
        if proposal.structured_patch is None:
            return RepairOutcome("REJECTED", error.error_id, proposal.proposal_id, reason="structured patch required")
        self.attempts += 1
        operation_id = proposal.proposal_id
        try:
            applied = self.applier.apply(proposal.structured_patch, operation_id=operation_id)
            verified = bool(verifier())
            regression_ok = bool(regression()) if verified else False
            if not verified or not regression_ok:
                self.applier.rollback(operation_id)
                return RepairOutcome("REJECTED", error.error_id, proposal.proposal_id, applied=True, rolled_back=True, reason="verifier or regression gate failed", evidence=(str(applied.get("backup", "")),))
            if experience is not None:
                self.kb.promote_verified(experience.experience_id, evidence_paths=(str(applied.get("backup", "")),), tests_passed=True, regression_passed=True)
            return RepairOutcome("VERIFIED", error.error_id, proposal.proposal_id, experience_id=experience.experience_id if experience else "", applied=True, verified=True, evidence=(str(applied.get("path", "")), str(applied.get("backup", ""))))
        except (OSError, ValueError, PermissionError) as exc:
            return RepairOutcome("REJECTED", error.error_id, proposal.proposal_id, reason=redact_text(str(exc)))

    def reuse_verified(self, error: ErrorEvent, *, proposal_factory: Callable[[ExperienceRecord], RepairProposal], verifier: Callable[[], bool], regression: Callable[[], bool]) -> RepairOutcome:
        matches = self.kb.retrieve(error)
        if not matches:
            return RepairOutcome("NO_VERIFIED_EXPERIENCE", error.error_id, reason="no compatible VERIFIED experience")
        record = matches[0]
        proposal = proposal_factory(record)
        outcome = self.apply_proposal(error, proposal, verifier=verifier, regression=regression, experience=record)
        if outcome.status != "VERIFIED":
            self.kb.record_result(record.experience_id, success=False)
        return outcome
