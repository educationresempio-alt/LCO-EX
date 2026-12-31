"""Central safe-execution wrapper for governed REAL actions."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Mapping
from uuid import uuid4

from .models import (
    ActionEvent,
    ActionPlan,
    ActionRecord,
    ApprovalBinding,
    ApprovalStatus,
    CheckpointRecord,
    DryRunResult,
    PreflightResult,
    RealActionStatus,
    now_iso,
    canonical_json,
    sha256_value,
)


class RealActionError(RuntimeError):
    """A governed action was rejected or could not be verified."""


Executor = Callable[[ActionRecord], Mapping[str, Any]]


class RealActionManager:
    """Persisted, immutable-plan action manager.

    The manager owns all transitions that can produce an external side effect.
    Vertical handlers register an executor, but cannot bypass plan, approval,
    pre-flight, dry-run, checkpoint or post-verification checks.
    """

    def __init__(self, state_dir: str | Path, workspace: str | Path) -> None:
        self.state_dir = Path(state_dir).expanduser().resolve()
        self.workspace = Path(workspace).expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.checkpoint_root = self.state_dir / "checkpoints"
        self.checkpoint_root.mkdir(parents=True, exist_ok=True)
        self._actions_path = self.state_dir / "actions.json"
        self._events_path = self.state_dir / "events.jsonl"
        self._actions: dict[str, ActionRecord] = {}
        self._executors: dict[str, Executor] = {}
        self._cancelled: set[str] = set()
        self._load()

    def register_executor(self, action_type: str, executor: Executor) -> None:
        self._executors[str(action_type)] = executor

    def create_plan(
        self,
        *,
        action_type: str,
        target: str | Path,
        run_id: str | None = None,
        workflow_id: str = "",
        agent_id: str = "",
        scope: Mapping[str, Any] | None = None,
        records_count: int = 0,
        files_involved: tuple[str, ...] | list[str] = (),
        input_hashes: Mapping[str, str] | None = None,
        expected_changes: Mapping[str, Any] | None = None,
        risk_level: str = "HIGH",
        rollback_supported: bool = False,
        dry_run_supported: bool = True,
        approval_required: bool = True,
        rollback_strategy: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> ActionRecord:
        normalized_target = self._normalize_target(target, action_type=action_type)
        normalized_files = tuple(self._normalize_file(item) for item in files_involved)
        hashes = dict(input_hashes or {})
        if not hashes and normalized_files:
            hashes = self._hash_files(normalized_files)
        limits = dict(scope or {})
        limits.setdefault("max_records", max(records_count, 1))
        limits.setdefault("max_files", max(len(normalized_files), 1))
        limits.setdefault("max_actions", 1)
        limits.setdefault("allowed_workspace", str(self.workspace))
        limits.setdefault("allowed_targets", [normalized_target])
        limits.setdefault("timeout_seconds", 300.0)
        limits.setdefault("max_retries", 0)
        plan = ActionPlan(
            action_id=f"action-{uuid4().hex}",
            run_id=run_id or f"run-{uuid4().hex}",
            workflow_id=workflow_id,
            agent_id=agent_id,
            action_type=str(action_type),
            target=normalized_target,
            scope=limits,
            records_count=int(records_count),
            files_involved=normalized_files,
            input_hashes=hashes,
            expected_changes=dict(expected_changes or {}),
            risk_level=str(risk_level),
            rollback_supported=bool(rollback_supported),
            dry_run_supported=bool(dry_run_supported),
            approval_required=bool(approval_required),
            rollback_strategy=str(rollback_strategy),
            metadata=dict(metadata or {}),
        )
        record = ActionRecord(plan)
        self._actions[plan.action_id] = record
        self._event(record, "ACTION_CREATED", {"scope": dict(plan.scope)})
        self._event(record, "PREVIEW_GENERATED", {"risk_level": plan.risk_level})
        self._save()
        return record

    def create_local_file_update(
        self,
        target: str | Path,
        new_content: str | bytes,
        *,
        run_id: str | None = None,
        workflow_id: str = "safe-local-file-update",
        agent_id: str = "lco",
        max_records: int = 1,
    ) -> ActionRecord:
        path = Path(self._normalize_file(target))
        old_bytes = path.read_bytes() if path.is_file() else b""
        new_bytes = new_content.encode("utf-8") if isinstance(new_content, str) else bytes(new_content)
        expected = {
            "old_sha256": hashlib.sha256(old_bytes).hexdigest() if path.exists() else "",
            "new_sha256": hashlib.sha256(new_bytes).hexdigest(),
            "new_content_b64": base64.b64encode(new_bytes).decode("ascii"),
            "side_effects_expected": True,
        }
        return self.create_plan(
            action_type="SAFE_LOCAL_FILE_UPDATE",
            target=path,
            run_id=run_id,
            workflow_id=workflow_id,
            agent_id=agent_id,
            scope={"max_records": max_records, "max_files": 1, "max_actions": 1},
            records_count=1,
            files_involved=(str(path),),
            input_hashes={str(path): str(expected["old_sha256"])},
            expected_changes=expected,
            risk_level="MEDIUM",
            rollback_supported=True,
            dry_run_supported=True,
            approval_required=True,
            rollback_strategy="restore_checkpoint_bytes",
        )

    def create_office_real_preparation(
        self,
        *,
        target: str = "office_ifep_surf",
        files_involved: tuple[str, ...] = (),
        records_count: int = 0,
        expected_changes: Mapping[str, Any] | None = None,
        run_id: str | None = None,
    ) -> ActionRecord:
        """Create a previewable Office/SURF action with REAL writes disabled."""
        return self.create_plan(
            action_type="OFFICE_REAL_ACTION_PREPARATION",
            target=target,
            run_id=run_id,
            workflow_id="office-real-action-preparation",
            agent_id="lco-office-agent",
            scope={"max_records": max(records_count, 1), "max_files": len(files_involved), "max_actions": 1},
            records_count=records_count,
            files_involved=files_involved,
            input_hashes=self._hash_files(files_involved, allow_missing=True) if files_involved else {},
            expected_changes=dict(expected_changes or {"real_enabled": False, "side_effects_expected": False}),
            risk_level="HIGH",
            rollback_supported=False,
            dry_run_supported=True,
            approval_required=True,
            metadata={"mode": "PREPARE", "real_enabled": False, "surf_writes": 0},
        )

    def get(self, action_id: str) -> ActionRecord:
        try:
            return self._actions[action_id]
        except KeyError as exc:
            raise RealActionError(f"azione non trovata: {action_id}") from exc

    def history(self) -> list[dict[str, Any]]:
        return [self._actions[key].as_dict() for key in sorted(self._actions, reverse=True)]

    def latest(self) -> dict[str, Any] | None:
        history = self.history()
        return history[0] if history else None

    def approve(
        self,
        action_id: str,
        *,
        user_confirmation_event: str,
        plan_hash: str | None = None,
        scope: Mapping[str, Any] | None = None,
    ) -> ActionRecord:
        record = self.get(action_id)
        if not user_confirmation_event.strip():
            raise RealActionError("approval richiede un evento di conferma esplicito")
        current_hash = record.plan_hash
        if plan_hash is not None and plan_hash != current_hash:
            self._invalidate(record, "plan_hash mismatch durante approval")
            raise RealActionError("piano modificato: approval invalidata")
        requested_scope = dict(scope or record.plan.scope)
        if sha256_value(requested_scope) != sha256_value(record.plan.scope):
            self._invalidate(record, "scope mismatch durante approval")
            raise RealActionError("scope modificato: approval invalidata")
        expires_at = ""
        ttl = float(record.plan.scope.get("approval_ttl_seconds", 3600))
        if ttl >= 0:
            expires_at = (datetime.now(UTC) + timedelta(seconds=ttl)).isoformat()
        record.approval = ApprovalBinding(record.plan.action_id, current_hash, sha256_value(requested_scope), user_confirmation_event, expires_at=expires_at)
        record.approval_status = ApprovalStatus.APPROVED
        record.status = RealActionStatus.APPROVED
        record.approved_at = now_iso()
        self._event(record, "APPROVED", {"user_confirmation_event": user_confirmation_event})
        self._save()
        return record

    def reject(self, action_id: str, reason: str = "approval rifiutata") -> ActionRecord:
        record = self.get(action_id)
        record.approval_status = ApprovalStatus.REJECTED
        record.status = RealActionStatus.SAFE_ABORT
        record.error = reason
        record.final_status = RealActionStatus.SAFE_ABORT.value
        self._event(record, "REJECTED", {"reason": reason})
        self._event(record, "SAFE_ABORT", {"reason": reason})
        self._save()
        return record

    def freeze(self, action_id: str) -> ActionRecord:
        record = self.get(action_id)
        self._validate_approval(record)
        if record.status is not RealActionStatus.APPROVED:
            raise RealActionError(f"piano non approvato: {record.status.value}")
        record.status = RealActionStatus.FROZEN
        self._event(record, "PLAN_FROZEN", {})
        self._save()
        return record

    def preflight(
        self,
        action_id: str,
        *,
        requested_records: int | None = None,
        requested_files: int | None = None,
        requested_actions: int | None = None,
        resolved_target: str | Path | None = None,
    ) -> PreflightResult:
        record = self.get(action_id)
        self._validate_approval(record)
        if record.status is not RealActionStatus.FROZEN:
            raise RealActionError("pre-flight richiede un piano FROZEN")
        record.status = RealActionStatus.PREFLIGHT
        self._event(record, "PREFLIGHT_STARTED", {})
        checks: dict[str, str] = {}
        errors: list[str] = []
        warnings: list[str] = []
        target = self._normalize_target(resolved_target or record.plan.target, action_type=record.plan.action_type)
        checks["target"] = "PASS" if target == record.plan.target else "FAIL"
        if target != record.plan.target:
            errors.append("target risolto diverso dal piano approvato")
        requested_records = record.plan.records_count if requested_records is None else requested_records
        requested_files = len(record.plan.files_involved) if requested_files is None else requested_files
        requested_actions = 1 if requested_actions is None else requested_actions
        max_records = int(record.plan.scope.get("max_records", record.plan.records_count))
        max_files = int(record.plan.scope.get("max_files", len(record.plan.files_involved)))
        max_actions = int(record.plan.scope.get("max_actions", 1))
        checks["scope_records"] = "PASS" if requested_records <= max_records else "FAIL"
        checks["scope_files"] = "PASS" if requested_files <= max_files else "FAIL"
        checks["scope_actions"] = "PASS" if requested_actions <= max_actions else "FAIL"
        if requested_records > max_records:
            errors.append(f"record scope superato: {requested_records}>{max_records}")
        if requested_files > max_files:
            errors.append(f"file scope superato: {requested_files}>{max_files}")
        if requested_actions > max_actions:
            errors.append(f"action scope superato: {requested_actions}>{max_actions}")
        allowed_targets = record.plan.scope.get("allowed_targets", [])
        if isinstance(allowed_targets, (list, tuple)) and allowed_targets and target not in {str(item) for item in allowed_targets}:
            errors.append("target fuori allowlist del piano")
        if record.plan.files_involved:
            current_hashes = self._hash_files(record.plan.files_involved, allow_missing=True)
            checks["input_hashes"] = "PASS" if current_hashes == dict(record.plan.input_hashes) else "FAIL"
            if current_hashes != dict(record.plan.input_hashes):
                errors.append("hash input cambiato dopo la preview")
        else:
            checks["input_hashes"] = "PASS"
        checks["approval"] = "PASS"
        checks["rollback"] = "PASS" if (record.plan.rollback_supported or not record.plan.approval_required) else "WARNING"
        if checks["rollback"] == "WARNING":
            warnings.append("rollback non disponibile per questa azione")
        status = "FAIL" if errors else "PASS"
        result = PreflightResult(status, checks, tuple(warnings), tuple(errors))
        record.preflight = result
        if errors:
            self._safe_abort(record, "; ".join(errors))
        else:
            self._event(record, "PREFLIGHT_PASSED", result.as_dict())
        self._save()
        return result

    def dry_run(
        self,
        action_id: str,
        *,
        resolved_target: str | Path | None = None,
        resolved_records: int | None = None,
        actual_changes: Mapping[str, Any] | None = None,
    ) -> DryRunResult:
        record = self.get(action_id)
        if record.status is not RealActionStatus.PREFLIGHT or not record.preflight or record.preflight.status != "PASS":
            raise RealActionError("dry-run richiede pre-flight PASS")
        record.status = RealActionStatus.DRY_RUN
        self._event(record, "DRY_RUN_STARTED", {})
        target = self._normalize_target(resolved_target or record.plan.target, action_type=record.plan.action_type)
        count = record.plan.records_count if resolved_records is None else int(resolved_records)
        changes = dict(actual_changes or record.plan.expected_changes)
        mismatches: list[str] = []
        if target != record.plan.target:
            mismatches.append("target dry-run diverso dal piano")
        if count != record.plan.records_count:
            mismatches.append("record count dry-run diverso dal piano")
        if sha256_value(changes) != sha256_value(record.plan.expected_changes):
            mismatches.append("expected changes dry-run diversi dal piano")
        result = DryRunResult("FAIL" if mismatches else "PASS", changes, (target,), count, mismatches=tuple(mismatches), side_effects_expected=False)
        record.dry_run = result
        if mismatches:
            self._safe_abort(record, "; ".join(mismatches))
        else:
            self._event(record, "DRY_RUN_PASSED", result.as_dict())
        self._save()
        return result

    def create_checkpoint(self, action_id: str) -> CheckpointRecord:
        record = self.get(action_id)
        if not record.plan.rollback_supported:
            raise RealActionError("checkpoint richiesto ma rollback non supportato")
        checkpoint_id = f"checkpoint-{uuid4().hex}"
        directory = self.checkpoint_root / checkpoint_id
        directory.mkdir(parents=True, exist_ok=False)
        files: list[str] = []
        for index, value in enumerate(record.plan.files_involved):
            source = Path(self._normalize_file(value))
            destination = directory / f"file-{index}.bin"
            if source.is_file():
                shutil.copy2(source, destination)
            else:
                destination.write_bytes(b"")
            files.append(str(source))
        checkpoint = CheckpointRecord(checkpoint_id, action_id, now_iso(), tuple(files), dict(record.plan.input_hashes), str(directory))
        record.checkpoint = checkpoint
        self._event(record, "CHECKPOINT_CREATED", checkpoint.as_dict())
        self._save()
        return checkpoint

    def execute(self, action_id: str, *, requested_records: int | None = None) -> ActionRecord:
        record = self.get(action_id)
        if record.status is not RealActionStatus.FROZEN:
            raise RealActionError("esecuzione richiede piano FROZEN")
        preflight = self.preflight(action_id, requested_records=requested_records)
        if preflight.status != "PASS":
            return record
        dry_run = self.dry_run(action_id)
        if dry_run.status != "PASS":
            return record
        if record.plan.rollback_supported:
            self.create_checkpoint(action_id)
        self._validate_approval(record)
        if action_id in self._cancelled:
            self._safe_abort(record, "azione fermata prima dell'esecuzione")
            return record
        record.status = RealActionStatus.EXECUTING
        record.executed_at = now_iso()
        self._event(record, "EXECUTION_STARTED", {})
        started = time.monotonic()
        try:
            executor = self._executors.get(record.plan.action_type)
            if executor is None:
                if record.plan.action_type == "SAFE_LOCAL_FILE_UPDATE":
                    result = self._execute_local_file(record)
                elif record.plan.action_type in {"OFFICE_REAL_ACTION_PREPARATION", "SURF_REAL_ACTION"}:
                    self._safe_abort(record, "azioni REAL Office/SURF disabilitate in ambiente di test")
                    return record
                else:
                    raise RealActionError(f"nessun executor governato per {record.plan.action_type}")
            else:
                result = dict(executor(record))
            timeout_seconds = float(record.plan.scope.get("timeout_seconds", 300.0))
            if time.monotonic() - started > timeout_seconds:
                raise RealActionError(f"timeout azione superato: {timeout_seconds:g}s")
            if action_id in self._cancelled:
                self._safe_abort(record, "azione fermata durante l'esecuzione")
                if record.checkpoint is not None and record.plan.rollback_supported:
                    self.rollback(action_id)
                return record
            record.result = dict(result)
            record.status = RealActionStatus.VERIFYING
            self._event(record, "VERIFY_STARTED", {})
            self._verify_result(record)
            record.status = RealActionStatus.COMPLETED
            record.final_status = RealActionStatus.COMPLETED.value
            record.completed_at = now_iso()
            self._event(record, "VERIFY_PASSED", record.result)
            self._event(record, "COMPLETED", record.result)
        except Exception as exc:
            record.error = str(exc)
            record.status = RealActionStatus.FAILED
            record.final_status = RealActionStatus.FAILED.value
            self._event(record, "VERIFY_FAILED", {"error": str(exc)})
            if record.checkpoint is not None and record.plan.rollback_supported:
                self.rollback(action_id)
        self._save()
        return record

    def stop(self, action_id: str, reason: str = "azione fermata dall'utente") -> ActionRecord:
        record = self.get(action_id)
        self._cancelled.add(action_id)
        if record.status not in {RealActionStatus.COMPLETED, RealActionStatus.ROLLED_BACK, RealActionStatus.SAFE_ABORT}:
            record.status = RealActionStatus.SAFE_ABORT
            record.error = reason
            record.final_status = RealActionStatus.SAFE_ABORT.value
            self._event(record, "EXECUTION_STOPPED", {"reason": reason})
            self._event(record, "SAFE_ABORT", {"reason": reason})
            self._save()
        return record

    def rollback(self, action_id: str) -> ActionRecord:
        record = self.get(action_id)
        if not record.plan.rollback_supported or record.checkpoint is None:
            raise RealActionError("rollback non disponibile")
        self._event(record, "ROLLBACK_STARTED", {})
        directory = Path(record.checkpoint.checkpoint_dir)
        for index, value in enumerate(record.plan.files_involved):
            target = Path(self._normalize_file(value))
            source = directory / f"file-{index}.bin"
            existed = bool(record.plan.input_hashes.get(str(target)))
            if existed:
                target.parent.mkdir(parents=True, exist_ok=True)
                self._atomic_write(target, source.read_bytes())
            elif target.exists():
                target.unlink()
        record.status = RealActionStatus.ROLLED_BACK
        record.final_status = RealActionStatus.ROLLED_BACK.value
        record.completed_at = now_iso()
        self._event(record, "ROLLBACK_COMPLETED", {})
        self._save()
        return record

    def invalidate(self, action_id: str, reason: str) -> ActionRecord:
        record = self.get(action_id)
        self._invalidate(record, reason)
        self._save()
        return record

    def _validate_approval(self, record: ActionRecord) -> None:
        if not record.plan.approval_required:
            return
        approval = record.approval
        if approval is None or record.approval_status is not ApprovalStatus.APPROVED:
            raise RealActionError("approval esplicita mancante")
        if approval.action_id != record.plan.action_id or approval.plan_hash != record.plan_hash or approval.scope_hash != sha256_value(record.plan.scope):
            self._invalidate(record, "approval non legata al piano corrente")
            raise RealActionError("approval invalidata: piano o scope non coincidono")
        if approval.expires_at and datetime.fromisoformat(approval.expires_at) <= datetime.now(UTC):
            record.approval_status = ApprovalStatus.EXPIRED
            self._invalidate(record, "approval scaduta")
            raise RealActionError("approval scaduta")

    def _invalidate(self, record: ActionRecord, reason: str) -> None:
        record.approval_status = ApprovalStatus.INVALIDATED
        record.status = RealActionStatus.SAFE_ABORT
        record.error = reason
        record.final_status = RealActionStatus.SAFE_ABORT.value
        self._event(record, "APPROVAL_INVALIDATED", {"reason": reason})
        self._event(record, "SAFE_ABORT", {"reason": reason})

    def _safe_abort(self, record: ActionRecord, reason: str) -> None:
        if record.approval_status is ApprovalStatus.APPROVED:
            record.approval_status = ApprovalStatus.INVALIDATED
        record.status = RealActionStatus.SAFE_ABORT
        record.error = reason
        record.final_status = RealActionStatus.SAFE_ABORT.value
        self._event(record, "SAFE_ABORT", {"reason": reason})

    def _execute_local_file(self, record: ActionRecord) -> Mapping[str, Any]:
        target = Path(self._normalize_file(record.plan.target))
        expected = record.plan.expected_changes
        content = base64.b64decode(str(expected.get("new_content_b64", "")))
        self._atomic_write(target, content)
        return {"target": str(target), "sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}

    def _verify_result(self, record: ActionRecord) -> None:
        if record.plan.action_type == "SAFE_LOCAL_FILE_UPDATE":
            target = Path(self._normalize_file(record.plan.target))
            expected_hash = str(record.plan.expected_changes.get("new_sha256", ""))
            if not target.is_file() or self._hash_file(target) != expected_hash:
                raise RealActionError("verifica post-azione fallita: hash output inatteso")
        elif record.result.get("verified") is not True:
            raise RealActionError("verifica post-azione mancante")

    def _normalize_target(self, value: str | Path, *, action_type: str) -> str:
        raw = str(value)
        if action_type in {"SAFE_LOCAL_FILE_UPDATE", "SAFE_LOCAL_ACTION"}:
            return str(self._normalize_file(raw))
        if action_type in {"OFFICE_REAL_ACTION_PREPARATION", "SURF_REAL_ACTION"}:
            return raw
        return raw

    def _normalize_file(self, value: str | Path) -> str:
        candidate = Path(value).expanduser()
        target = (self.workspace / candidate if not candidate.is_absolute() else candidate).resolve()
        if target != self.workspace and self.workspace not in target.parents:
            raise RealActionError(f"percorso fuori workspace: {target}")
        return str(target)

    def _hash_files(self, values: tuple[str, ...] | list[str], *, allow_missing: bool = False) -> dict[str, str]:
        result: dict[str, str] = {}
        for value in values:
            path = Path(self._normalize_file(value))
            if not Path(path).is_file():
                if allow_missing:
                    result[str(path)] = ""
                    continue
                raise RealActionError(f"file input non trovato: {path}")
            result[str(path)] = self._hash_file(path)
        return result

    @staticmethod
    def _hash_file(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @staticmethod
    def _atomic_write(target: Path, data: bytes) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    def _event(self, record: ActionRecord, event: str, details: Mapping[str, Any]) -> None:
        item = ActionEvent(event, record.plan.action_id, record.plan.run_id, record.status.value, details=dict(details), plan_hash=record.plan_hash)
        record.events.append(item)
        with self._events_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(item.as_dict(), ensure_ascii=False, sort_keys=True, default=str) + "\n")

    def _save(self) -> None:
        payload = {key: value.as_dict() for key, value in self._actions.items()}
        serializable = json.loads(canonical_json(payload))
        temporary = self._actions_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(serializable, ensure_ascii=False, indent=2, sort_keys=True, default=str), encoding="utf-8")
        os.replace(temporary, self._actions_path)

    def _load(self) -> None:
        if not self._actions_path.is_file():
            return
        try:
            raw = json.loads(self._actions_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(raw, dict):
            return
        # Persisted records remain inspectable after restart.  Full live
        # executor reconstruction is intentionally not attempted: an action
        # that was executing during a crash is recovered as SAFE_ABORT.
        for action_id, payload in raw.items():
            try:
                plan_data = dict(payload["plan"])
                plan_data.pop("plan_hash", None)
                plan_data["scope"] = dict(plan_data.get("scope", {}))
                plan_data["files_involved"] = tuple(plan_data.get("files_involved", []))
                plan_data["input_hashes"] = dict(plan_data.get("input_hashes", {}))
                plan_data["expected_changes"] = dict(plan_data.get("expected_changes", {}))
                plan_data["metadata"] = dict(plan_data.get("metadata", {}))
                plan = ActionPlan(**plan_data)
                status = RealActionStatus(str(payload.get("status", RealActionStatus.SAFE_ABORT.value)))
                if status in {RealActionStatus.EXECUTING, RealActionStatus.VERIFYING, RealActionStatus.PREFLIGHT, RealActionStatus.DRY_RUN}:
                    status = RealActionStatus.SAFE_ABORT
                approval_data = payload.get("approval")
                approval = None
                if isinstance(approval_data, dict):
                    approval = ApprovalBinding(
                        str(approval_data.get("action_id", action_id)),
                        str(approval_data.get("plan_hash", plan.plan_hash)),
                        str(approval_data.get("scope_hash", sha256_value(plan.scope))),
                        str(approval_data.get("user_confirmation_event", "recovered")),
                        str(approval_data.get("approved_at", "")),
                        str(approval_data.get("expires_at", "")),
                        ApprovalStatus(str(approval_data.get("status", ApprovalStatus.APPROVED.value))),
                    )
                checkpoint_data = payload.get("checkpoint")
                checkpoint = None
                if isinstance(checkpoint_data, dict):
                    checkpoint = CheckpointRecord(
                        str(checkpoint_data.get("checkpoint_id", "")),
                        action_id,
                        str(checkpoint_data.get("created_at", "")),
                        tuple(str(item) for item in checkpoint_data.get("files", [])),
                        dict(checkpoint_data.get("input_hashes", {})),
                        str(checkpoint_data.get("checkpoint_dir", "")),
                        str(checkpoint_data.get("status", "CREATED")),
                    )
                events = [
                    ActionEvent(
                        str(item.get("event", "")),
                        action_id,
                        str(item.get("run_id", plan.run_id)),
                        str(item.get("status", status.value)),
                        str(item.get("timestamp", "")),
                        dict(item.get("details", {})),
                        str(item.get("plan_hash", plan.plan_hash)),
                    )
                    for item in payload.get("events", [])
                    if isinstance(item, dict)
                ]
                preflight_data = payload.get("preflight")
                preflight = None
                if isinstance(preflight_data, dict):
                    preflight = PreflightResult(
                        str(preflight_data.get("status", "FAIL")),
                        dict(preflight_data.get("checks", {})),
                        tuple(str(item) for item in preflight_data.get("warnings", [])),
                        tuple(str(item) for item in preflight_data.get("errors", [])),
                    )
                dry_run_data = payload.get("dry_run")
                dry_run = None
                if isinstance(dry_run_data, dict):
                    dry_run = DryRunResult(
                        str(dry_run_data.get("status", "FAIL")),
                        dict(dry_run_data.get("planned_changes", {})),
                        tuple(str(item) for item in dry_run_data.get("resolved_targets", [])),
                        int(dry_run_data.get("resolved_record_count", 0)),
                        tuple(str(item) for item in dry_run_data.get("warnings", [])),
                        tuple(str(item) for item in dry_run_data.get("mismatches", [])),
                        bool(dry_run_data.get("side_effects_expected", False)),
                    )
                self._actions[action_id] = ActionRecord(
                    plan,
                    status=status,
                    approval_status=ApprovalStatus(str(payload.get("approval_status", ApprovalStatus.PENDING.value))),
                    approval=approval,
                    checkpoint=checkpoint,
                    preflight=preflight,
                    dry_run=dry_run,
                    result=dict(payload.get("result", {})),
                    error="runtime recovery: esecuzione interrotta" if status is RealActionStatus.SAFE_ABORT and not payload.get("error") else str(payload.get("error", "")),
                    final_status=str(payload.get("final_status", status.value)),
                    created_at=str(payload.get("created_at", plan.created_at)),
                    approved_at=str(payload.get("approved_at", "")),
                    executed_at=str(payload.get("executed_at", "")),
                    completed_at=str(payload.get("completed_at", "")),
                    events=events,
                )
            except (KeyError, TypeError, ValueError):
                continue


__all__ = ["RealActionError", "RealActionManager"]
