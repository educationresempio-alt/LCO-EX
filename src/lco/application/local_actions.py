"""Deterministic, allowlisted local filesystem actions for explicit requests."""
from __future__ import annotations

import ctypes
import os
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Callable, Mapping

from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest


class IntentClass(StrEnum):
    CHAT_ONLY = "CHAT_ONLY"
    PLAN_ONLY = "PLAN_ONLY"
    READ_ACTION = "READ_ACTION"
    WRITE_ACTION = "WRITE_ACTION"
    DESTRUCTIVE_ACTION = "DESTRUCTIVE_ACTION"
    UNKNOWN_ACTION = "UNKNOWN_ACTION"


class RequestedAction(StrEnum):
    CREATE_DIRECTORY = "create_directory"
    CREATE_FILE = "create_file"
    WRITE_FILE = "write_file"
    RENAME = "rename"
    READ_METADATA = "read_metadata"
    LIST_DIRECTORY = "list_directory"


class LocalActionError(ValueError):
    """Raised when an explicit local action cannot be safely interpreted."""


@dataclass(frozen=True)
class ActionIntent:
    intent_class: IntentClass
    requested_action: RequestedAction | None = None
    location: str = ""
    name: str = ""
    reason: str = ""

    def as_dict(self) -> dict[str, str | None]:
        payload = asdict(self)
        payload["intent_class"] = self.intent_class.value
        payload["requested_action"] = (
            self.requested_action.value if self.requested_action else None
        )
        return payload

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> "ActionIntent":
        action = payload.get("requested_action")
        return cls(
            IntentClass(str(payload.get("intent_class", IntentClass.UNKNOWN_ACTION))),
            RequestedAction(str(action)) if action else None,
            str(payload.get("location", "")),
            str(payload.get("name", "")),
            str(payload.get("reason", "")),
        )


def classify_intent(text: str) -> ActionIntent:
    """Classify only clear local requests; ambiguity never becomes an effect."""
    normalized = " ".join(text.casefold().strip().split())
    if not normalized:
        return ActionIntent(IntentClass.UNKNOWN_ACTION, reason="empty request")
    if any(word in normalized for word in ("elimina", "cancella", "rimuovi")):
        return ActionIntent(IntentClass.DESTRUCTIVE_ACTION, reason="destructive verb")
    if any(
        word in normalized
        for word in ("crea", "creami", "creare", "voglio", "prepara")
    ) and any(
        word in normalized for word in ("cartella", "directory")
    ):
        location = _location_from_text(normalized)
        name = _name_from_text(text)
        if location and name:
            return ActionIntent(
                IntentClass.WRITE_ACTION,
                RequestedAction.CREATE_DIRECTORY,
                location,
                name,
                "explicit create-directory request",
            )
        return ActionIntent(
            IntentClass.UNKNOWN_ACTION,
            RequestedAction.CREATE_DIRECTORY,
            location,
            name,
            "directory request needs an allowed location and a valid name",
        )
    if any(word in normalized for word in ("elenca", "mostra", "verifica", "leggi")):
        return ActionIntent(IntentClass.READ_ACTION, reason="read-only verb")
    if any(word in normalized for word in ("piano", "pianifica", "progetta")):
        return ActionIntent(IntentClass.PLAN_ONLY, reason="planning request")
    return ActionIntent(IntentClass.CHAT_ONLY, reason="no external effect requested")


def _location_from_text(text: str) -> str:
    if "desktop" in text:
        return "desktop"
    if any(word in text for word in ("documenti", "documents")):
        return "documents"
    if any(word in text for word in ("download", "scaricamenti")):
        return "downloads"
    if "workspace" in text:
        return "workspace"
    return ""


def _name_from_text(text: str) -> str:
    patterns = (
        # Covers the natural-language forms used by the GUI acceptance flow,
        # including "che si chiama", "chiamata" and "con il nome".
        r"\b(?:si\s+)?(?:chiama|chima|chiamata|nome)\s+(.+)$",
        r"\b(?:cartella|directory)\b.*?\b(?:chiamata|denominata|con\s+(?:il\s+)?nome)\s+(.+)$",
        r"\b(?:cartella|directory)\s+(?:chiamata|denominata|con\s+(?:il\s+)?nome)\s+(.+)$",
        # A direct "la cartella <name>" / "una cartella <name>" request is
        # unambiguous once the location has already been identified.
        r"\b(?:la|una|una\s+nuova|nuova)\s+(?:cartella|directory)\s+([\w .-]+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip().strip(" .!?\"'")
    return ""


class KnownFolderResolver:
    """Resolve user folders without assuming a fixed Windows profile path."""

    _FOLDER_IDS = {
        "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
        "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
        "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    }

    def __init__(
        self,
        environment: Mapping[str, str] | None = None,
        home: Path | None = None,
        known_folder: Callable[[str], Path | None] | None = None,
    ) -> None:
        self.environment = dict(environment or os.environ)
        self.home = (home or Path.home()).expanduser()
        self._known_folder = known_folder or self._windows_known_folder

    def resolve(self, location: str) -> Path:
        if location not in self._FOLDER_IDS:
            raise LocalActionError(f"unsupported known folder: {location}")
        configured = self.environment.get(f"LCO_{location.upper()}_PATH")
        candidates = [Path(configured)] if configured else []
        explicit_home = self.home.resolve() != Path.home().expanduser().resolve()
        home_candidate = None
        if location == "desktop":
            onedrive = self.environment.get("OneDrive") or self.environment.get(
                "OneDriveConsumer"
            )
            if onedrive:
                home_candidate = Path(onedrive) / "Desktop"
            else:
                home_candidate = self.home / "Desktop"
        elif location == "documents":
            home_candidate = self.home / "Documents"
        else:
            home_candidate = self.home / "Downloads"
        if home_candidate is not None and explicit_home:
            candidates.append(home_candidate)
        known = self._known_folder(location)
        if known:
            candidates.append(known)
        if home_candidate is not None and not explicit_home:
            candidates.append(home_candidate)
        for candidate in candidates:
            if candidate.exists() and candidate.is_dir():
                return candidate.resolve()
        raise LocalActionError(f"unable to resolve existing {location} folder")

    def _windows_known_folder(self, location: str) -> Path | None:
        if os.name != "nt":
            return None
        try:
            import uuid

            class Guid(ctypes.Structure):
                _fields_ = [
                    ("Data1", ctypes.c_uint32),
                    ("Data2", ctypes.c_uint16),
                    ("Data3", ctypes.c_uint16),
                    ("Data4", ctypes.c_ubyte * 8),
                ]

            value = uuid.UUID(self._FOLDER_IDS[location])
            guid = Guid(
                value.time_low,
                value.time_mid,
                value.time_hi_version,
                (ctypes.c_ubyte * 8)(*value.bytes[8:]),
            )
            result = ctypes.c_wchar_p()
            code = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(result)
            )
            if code != 0 or not result.value:
                return None
            path = Path(result.value)
            ctypes.windll.ole32.CoTaskMemFree(result)
            return path
        except (AttributeError, OSError, ValueError):
            return None


class LocalFilesystemPolicy:
    """Allow only explicit child paths under configured user-safe roots."""

    def __init__(
        self,
        workspace: Path,
        action_roots: tuple[Path, ...] = (),
        resolver: KnownFolderResolver | None = None,
    ) -> None:
        self.workspace = workspace.expanduser().resolve()
        self.resolver = resolver or KnownFolderResolver()
        roots = list(action_roots)
        for location in ("desktop", "documents", "downloads"):
            try:
                roots.append(self.resolver.resolve(location))
            except LocalActionError:
                continue
        roots.extend((self.workspace, self.workspace / ".lco-actions"))
        self.roots = tuple(dict.fromkeys(root.expanduser().resolve() for root in roots))

    def target_for(self, intent: ActionIntent) -> Path:
        if intent.location == "workspace":
            parent = self.workspace
        else:
            parent = self.resolver.resolve(intent.location)
        self._validate_name(intent.name)
        target = parent / intent.name
        self.authorize(target)
        return target

    def authorize(self, target: Path) -> Path:
        raw = str(target)
        if raw.startswith("\\\\") or raw.startswith("\\\\?\\"):
            raise LocalActionError("UNC and device paths are not allowed")
        if ".." in target.parts:
            raise LocalActionError("path traversal is not allowed")
        resolved = target.expanduser().resolve(strict=False)
        if any(parent.is_symlink() for parent in (target.parent, *target.parents)):
            raise LocalActionError("symlink target is not allowed")
        if not any(_is_relative_to(resolved, root) for root in self.roots):
            raise LocalActionError("target is outside the local action allowlist")
        return resolved

    @staticmethod
    def _validate_name(name: str) -> None:
        if not name or name in {".", ".."}:
            raise LocalActionError("a non-empty directory name is required")
        if any(char in name for char in '<>:"/\\|?*') or ".." in name:
            raise LocalActionError("invalid directory name")
        if name.endswith((".", " ")):
            raise LocalActionError("directory names cannot end with a dot or space")


class LocalFilesystemExecutor:
    """Execute the small allowlisted filesystem surface using pathlib only."""

    name = "local_filesystem"

    def __init__(self, policy: LocalFilesystemPolicy) -> None:
        self.policy = policy

    def execute(self, request: TaskRequest) -> TaskResult:
        intent = _intent_from_request(request)
        if intent.intent_class is not IntentClass.WRITE_ACTION:
            return _unavailable(request, intent, "no safe write action was identified")
        if intent.requested_action is not RequestedAction.CREATE_DIRECTORY:
            return _unavailable(request, intent, "requested action has no local executor")
        started = _timestamp()
        try:
            target = self.policy.target_for(intent)
        except LocalActionError as exc:
            return _failed(request, intent, 0, "BLOCKED_POLICY", str(exc), started)
        try:
            target.mkdir(parents=False, exist_ok=False)
            state = "CREATED"
            effect_applied = True
        except FileExistsError:
            if not target.is_dir() or target.is_symlink():
                return _failed(
                    request,
                    intent,
                    1,
                    "EXECUTION_FAILED",
                    "target already exists and is not a safe directory",
                    started,
                    target,
                )
            state = "ALREADY_EXISTS"
            effect_applied = False
        except PermissionError as exc:
            return _failed(request, intent, 1, "EXECUTION_FAILED", "filesystem access denied", started, target, exc)
        except OSError as exc:
            return _failed(request, intent, 1, "EXECUTION_FAILED", "filesystem operation failed", started, target, exc)
        verification = {
            "performed": True,
            "success": target.exists() and target.is_dir(),
            "exists": target.exists(),
            "is_directory": target.is_dir(),
            "verified_at": _timestamp(),
            "method": "pathlib",
        }
        output = _output(
            intent,
            target,
            1,
            effect_applied,
            verification,
            "ALLOW_LOW_RISK",
            started,
            state,
        )
        if not verification["success"]:
            return TaskResult(
                task_id=request.task_id,
                status=TaskResultStatus.FAILED,
                summary="filesystem verification failed",
                output=output,
                errors=["VERIFICATION_FAILED"],
                verification=verification,
            )
        return TaskResult(
            task_id=request.task_id,
            status=TaskResultStatus.COMPLETED,
            summary="directory created" if effect_applied else "directory already exists",
            output=output,
            verification=verification,
        )


def action_metadata(title: str, requested_handler: str = "echo") -> dict[str, object]:
    # The OpenClaw compatibility layer is intentionally consulted before the
    # generic Echo fallback.  It returns only capabilities backed by a bounded
    # native LCO executor; unrecognised requests retain the existing path.
    from lco.openclaw.capabilities import OpenClawCapabilityRouter

    capability = OpenClawCapabilityRouter._classify_impl(title)
    if capability is not None:
        write_intents = {
            "CREATE_TEXT_FILE",
            "WRITE_TEXT_FILE",
            "CREATE_CSV",
            "CREATE_MARKDOWN",
            "CREATE_NOTE",
            "COPY_FILE",
            "RENAME_FILE",
            "MOVE_FILE",
            "MULTI_ACTION",
        }
        intent_class = (
            IntentClass.WRITE_ACTION
            if capability.intent in write_intents
            else IntentClass.READ_ACTION
        )
        return {
            "handler": "openclaw_capability_router",
            "requested_handler": requested_handler,
            "intent_class": intent_class.value,
            "capability_request": asdict(capability),
            "provider_selected": "local_deterministic",
            "capability_source": "openclaw-reference-derived",
        }
    intent = classify_intent(title)
    selected = "local_filesystem" if intent.intent_class is IntentClass.WRITE_ACTION else requested_handler
    return {
        "handler": selected,
        "requested_handler": requested_handler,
        "intent_class": intent.intent_class.value,
        "action_intent": intent.as_dict(),
        "provider_selected": "local_deterministic",
    }


def action_audit(result: TaskResult, metadata: Mapping[str, object]) -> dict[str, object]:
    output = result.output if isinstance(result.output, dict) else {}
    verification = output.get("verification", result.verification)
    return {
        "intent_class": output.get("intent_class", metadata.get("intent_class")),
        "requested_action": output.get("requested_action"),
        "executor_selected": output.get("executor", metadata.get("handler")),
        "provider_selected": metadata.get("provider_selected", "local_deterministic"),
        "execution_mode": metadata.get("execution_mode", "local_only"),
        "interpretation_provider": metadata.get("interpretation_provider", "local_model"),
        "cloud_used": bool(metadata.get("cloud_used", False)),
        "attempt_id": "attempt-1" if output.get("attempts", 0) else None,
        "attempt_count": output.get("attempts", 0),
        "resolved_target": output.get("resolved_path"),
        "policy_decision": output.get("policy_decision"),
        "execution_started_at": output.get("execution_started_at"),
        "execution_finished_at": output.get("execution_finished_at"),
        "verification_method": verification.get("method") if isinstance(verification, dict) else None,
        "verification_result": verification,
        "final_status": result.status.value,
    }


def _intent_from_request(request: TaskRequest) -> ActionIntent:
    raw = request.metadata.get("action_intent")
    return ActionIntent.from_dict(raw) if isinstance(raw, Mapping) else classify_intent(request.title)


def _unavailable(request: TaskRequest, intent: ActionIntent, reason: str) -> TaskResult:
    return TaskResult(
        task_id=request.task_id,
        status=TaskResultStatus.UNAVAILABLE,
        summary=reason,
        output={
            "intent_class": intent.intent_class.value,
            "requested_action": intent.requested_action.value if intent.requested_action else None,
            "executor": "none",
            "attempts": 0,
            "effect_applied": False,
            "verification": {"performed": False, "success": False},
            "policy_decision": "NO_EXECUTOR_AVAILABLE",
        },
        errors=["NO_EXECUTOR_AVAILABLE"],
    )


def _failed(
    request: TaskRequest,
    intent: ActionIntent,
    attempts: int,
    status: str,
    message: str,
    started: str,
    target: Path | None = None,
    exc: OSError | None = None,
) -> TaskResult:
    verification = {
        "performed": target is not None,
        "success": False,
        "exists": target.exists() if target else False,
        "is_directory": target.is_dir() if target else False,
        "verified_at": _timestamp(),
        "method": "pathlib" if target else None,
    }
    output = _output(intent, target, attempts, False, verification, status, started, status)
    if exc:
        output["error_type"] = type(exc).__name__
    return TaskResult(
        task_id=request.task_id,
        status=TaskResultStatus.FAILED if attempts else TaskResultStatus.UNAVAILABLE,
        summary=message,
        output=output,
        errors=[status, message],
        verification=verification,
    )


def _output(
    intent: ActionIntent,
    target: Path | None,
    attempts: int,
    effect_applied: bool,
    verification: dict[str, object],
    policy_decision: str,
    started: str,
    state: str,
) -> dict[str, object]:
    return {
        "intent_class": intent.intent_class.value,
        "requested_action": intent.requested_action.value if intent.requested_action else None,
        "resolved_path": str(target) if target else None,
        "location": intent.location,
        "name": intent.name,
        "attempts": attempts,
        "executor": "local_filesystem",
        "effect_applied": effect_applied,
        "verification": verification,
        "policy_decision": policy_decision,
        "execution_started_at": started,
        "execution_finished_at": _timestamp(),
        "action_state": state,
    }


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
