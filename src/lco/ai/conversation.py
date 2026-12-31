"""Conversational orchestration for the LCO AI assistants surface.

The module keeps the visible chat in plain language while the runtime stores a
persistent conversation state, compiles a typed intent JSON, resolves resources
deterministically and maps the request to existing workers or capabilities.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterable, Sequence
from uuid import uuid4

from lco.ai.provider import ProviderUnavailableError
from lco.ai.turns import PendingQuestion, TaskRelation, TaskRelationResolver, TurnContext
from lco.application.local_actions import KnownFolderResolver, LocalActionError
from lco.local_intelligence import select_operational_profile


class ConversationStatus(StrEnum):
    UNDERSTAND = "UNDERSTAND"
    RESOLVE = "RESOLVE"
    ASK_IF_NEEDED = "ASK_IF_NEEDED"
    PLAN = "PLAN"
    VALIDATE = "VALIDATE"
    APPROVE_IF_NEEDED = "APPROVE_IF_NEEDED"
    ACT = "ACT"
    OBSERVE = "OBSERVE"
    REPLAN_OR_COMPLETE = "REPLAN_OR_COMPLETE"
    BLOCKED = "BLOCKED"


class ConversationIntent(StrEnum):
    OPEN_APPLICATION = "open_application"
    WEB_SEARCH = "web_search"
    BROWSER_TASK = "web_search"
    INSPECT_FOLDER = "inspect_folder"
    INSPECT_FILES = "inspect_files"
    COMPARE_DOCUMENTS = "compare_documents"
    CREATE_DOCUMENT = "create_document"
    ORGANIZE_FILES = "organize_files"
    ANALYZE_ARCHIVE = "analyze_archive"
    INSPECT_PROJECT = "inspect_project"
    CREATE_AGENT = "create_agent"
    CODING_TASK = "coding_task"
    DEVELOPER_TASK = "coding_task"
    CONTINUE_TASK = "continue_task"
    GENERAL_CHAT = "chat"
    CLARIFY = "clarify"


SUPPORTED_INTENTS: tuple[str, ...] = tuple(item.value for item in ConversationIntent)


@dataclass(frozen=True)
class ConversationMessage:
    role: str
    content: str
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    request_id: str = ""
    turn_id: str = ""


@dataclass(frozen=True)
class ResourceResolution:
    kind: str
    query: str
    status: str
    resolved: tuple[str, ...] = ()
    selected: str = ""
    options: tuple[str, ...] = ()
    reason: str = ""
    requires_confirmation: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "query": self.query,
            "status": self.status,
            "resolved": list(self.resolved),
            "selected": self.selected,
            "options": list(self.options),
            "reason": self.reason,
            "requires_confirmation": self.requires_confirmation,
        }


@dataclass(frozen=True)
class CompiledIntent:
    intent: str
    entities: dict[str, Any]
    resolved_resources: dict[str, object]
    missing_information: tuple[str, ...]
    capabilities_required: tuple[str, ...]
    proposed_actions: tuple[dict[str, Any], ...]
    write_required: bool
    confirmation_required: bool
    success_criteria: tuple[str, ...]
    next_question: str | None
    plain_summary: str
    technical_summary: str
    worker: str
    task_relation: str = TaskRelation.NEW_TASK.value
    request_id: str = ""
    turn_id: str = ""
    assistant_id: str = "lco-ai"
    pending_question_id: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "intent": self.intent,
            "entities": self.entities,
            "resolved_resources": self.resolved_resources,
            "missing_information": list(self.missing_information),
            "capabilities_required": list(self.capabilities_required),
            "proposed_actions": list(self.proposed_actions),
            "write_required": self.write_required,
            "confirmation_required": self.confirmation_required,
            "success_criteria": list(self.success_criteria),
            "next_question": self.next_question,
            "plain_summary": self.plain_summary,
            "technical_summary": self.technical_summary,
            "worker": self.worker,
            "task_relation": self.task_relation,
            "request_id": self.request_id,
            "turn_id": self.turn_id,
            "assistant_id": self.assistant_id,
            "pending_question_id": self.pending_question_id,
        }


@dataclass
class ConversationState:
    conversation_id: str
    original_objective: str = ""
    messages: list[ConversationMessage] = field(default_factory=list)
    acquired_information: dict[str, str] = field(default_factory=dict)
    missing_information: list[str] = field(default_factory=list)
    resources: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    active_resource_type: str = ""
    active_resource_path: str = ""
    active_resource_name: str = ""
    active_listing: list[dict[str, object]] = field(default_factory=list)
    active_task: str = ""
    last_result: str = ""
    performed_operations: list[str] = field(default_factory=list)
    allowed_follow_ups: list[str] = field(default_factory=list)
    intent: str = ""
    requested_operations: list[str] = field(default_factory=list)
    required_permissions: list[str] = field(default_factory=list)
    asked_questions: list[str] = field(default_factory=list)
    expected_answer: str = ""
    current_plan: dict[str, object] | None = None
    execution_state: str = "IDLE"
    last_summary: str = ""
    last_technical_summary: str = ""
    assistant_id: str = "lco-ai"
    active_task_id: str = ""
    task_relation: str = TaskRelation.NEW_TASK.value
    current_request_id: str = ""
    current_turn_id: str = ""
    pending_question: PendingQuestion | None = None
    provider_telemetry: dict[str, object] = field(default_factory=dict)
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_dict(self) -> dict[str, object]:
        return {
            "conversation_id": self.conversation_id,
            "original_objective": self.original_objective,
            "messages": [asdict(item) for item in self.messages],
            "acquired_information": dict(self.acquired_information),
            "missing_information": list(self.missing_information),
            "resources": {name: list(items) for name, items in self.resources.items()},
            "active_resource_type": self.active_resource_type,
            "active_resource_path": self.active_resource_path,
            "active_resource_name": self.active_resource_name,
            "active_listing": list(self.active_listing),
            "active_task": self.active_task,
            "last_result": self.last_result,
            "performed_operations": list(self.performed_operations),
            "allowed_follow_ups": list(self.allowed_follow_ups),
            "intent": self.intent,
            "requested_operations": list(self.requested_operations),
            "required_permissions": list(self.required_permissions),
            "asked_questions": list(self.asked_questions),
            "expected_answer": self.expected_answer,
            "current_plan": self.current_plan,
            "execution_state": self.execution_state,
            "last_summary": self.last_summary,
            "last_technical_summary": self.last_technical_summary,
            "assistant_id": self.assistant_id,
            "active_task_id": self.active_task_id,
            "task_relation": self.task_relation,
            "current_request_id": self.current_request_id,
            "current_turn_id": self.current_turn_id,
            "pending_question": self.pending_question.as_dict() if self.pending_question else None,
            "provider_telemetry": dict(self.provider_telemetry),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> "ConversationState":
        raw_messages = payload.get("messages", [])
        messages: list[ConversationMessage] = []
        if isinstance(raw_messages, list):
            for item in raw_messages:
                if isinstance(item, dict):
                    messages.append(
                        ConversationMessage(
                            role=str(item.get("role", "user")),
                            content=str(item.get("content", "")),
                            created_at=str(item.get("created_at", datetime.now(UTC).isoformat())),
                            request_id=str(item.get("request_id", "")),
                            turn_id=str(item.get("turn_id", "")),
                        )
                    )
        resources: dict[str, list[dict[str, object]]] = {}
        raw_resources = payload.get("resources", {})
        if isinstance(raw_resources, dict):
            for key, value in raw_resources.items():
                if isinstance(value, list):
                    resources[str(key)] = [item for item in value if isinstance(item, dict)]
        raw_active_listing = payload.get("active_listing", [])
        active_listing: list[dict[str, object]] = []
        if isinstance(raw_active_listing, list):
            active_listing = [item for item in raw_active_listing if isinstance(item, dict)]
        raw_acquired = payload.get("acquired_information", {})
        acquired_information: dict[str, str] = {}
        if isinstance(raw_acquired, dict):
            acquired_information = {str(k): str(v) for k, v in raw_acquired.items()}
        raw_missing = payload.get("missing_information", [])
        missing_information: list[str] = []
        if isinstance(raw_missing, list):
            missing_information = [str(item) for item in raw_missing]
        raw_requested = payload.get("requested_operations", [])
        requested_operations: list[str] = []
        if isinstance(raw_requested, list):
            requested_operations = [str(item) for item in raw_requested]
        raw_permissions = payload.get("required_permissions", [])
        required_permissions: list[str] = []
        if isinstance(raw_permissions, list):
            required_permissions = [str(item) for item in raw_permissions]
        raw_questions = payload.get("asked_questions", [])
        asked_questions: list[str] = []
        if isinstance(raw_questions, list):
            asked_questions = [str(item) for item in raw_questions]
        raw_current_plan = payload.get("current_plan")
        current_plan = raw_current_plan if isinstance(raw_current_plan, dict) else None
        raw_pending = payload.get("pending_question")
        pending_question = PendingQuestion.from_dict(raw_pending) if isinstance(raw_pending, dict) else None
        raw_telemetry = payload.get("provider_telemetry", {})
        provider_telemetry = dict(raw_telemetry) if isinstance(raw_telemetry, dict) else {}
        raw_performed_operations = payload.get("performed_operations", [])
        performed_operations: list[str] = []
        if isinstance(raw_performed_operations, list):
            performed_operations = [str(item) for item in raw_performed_operations]
        raw_allowed_follow_ups = payload.get("allowed_follow_ups", [])
        allowed_follow_ups: list[str] = []
        if isinstance(raw_allowed_follow_ups, list):
            allowed_follow_ups = [str(item) for item in raw_allowed_follow_ups]
        return cls(
            conversation_id=str(payload.get("conversation_id", uuid4().hex)),
            original_objective=str(payload.get("original_objective", "")),
            messages=messages,
            acquired_information=acquired_information,
            missing_information=missing_information,
            resources=resources,
            active_resource_type=str(payload.get("active_resource_type", "")),
            active_resource_path=str(payload.get("active_resource_path", "")),
            active_resource_name=str(payload.get("active_resource_name", "")),
            active_listing=active_listing,
            active_task=str(payload.get("active_task", "")),
            last_result=str(payload.get("last_result", "")),
            performed_operations=performed_operations,
            allowed_follow_ups=allowed_follow_ups,
            intent=str(payload.get("intent", "")),
            requested_operations=requested_operations,
            required_permissions=required_permissions,
            asked_questions=asked_questions,
            expected_answer=str(payload.get("expected_answer", "")),
            current_plan=current_plan,
            execution_state=str(payload.get("execution_state", "IDLE")),
            last_summary=str(payload.get("last_summary", "")),
            last_technical_summary=str(payload.get("last_technical_summary", "")),
            assistant_id=str(payload.get("assistant_id", "lco-ai")),
            active_task_id=str(payload.get("active_task_id", "")),
            task_relation=str(payload.get("task_relation", TaskRelation.NEW_TASK.value)),
            current_request_id=str(payload.get("current_request_id", "")),
            current_turn_id=str(payload.get("current_turn_id", "")),
            pending_question=pending_question,
            provider_telemetry=provider_telemetry,
            updated_at=str(payload.get("updated_at", datetime.now(UTC).isoformat())),
        )


@dataclass(frozen=True)
class ConversationTaskRequest:
    title: str
    handler: str
    metadata: dict[str, object]
    summary: str
    requires_confirmation: bool


@dataclass(frozen=True)
class ConversationDraft:
    conversation_id: str
    state: ConversationStatus
    intent: str
    title: str
    name: str
    purpose: str
    folders: tuple[str, ...]
    domains: tuple[str, ...]
    mode: str
    max_steps: int
    actions: tuple[str, ...]
    confirmations: tuple[str, ...]
    stop_condition: str
    question: str
    summary: str
    technical_summary: str
    resolved_resources: dict[str, object]
    missing_information: tuple[str, ...]
    capabilities_required: tuple[str, ...]
    proposed_actions: tuple[dict[str, Any], ...]
    write_required: bool
    confirmation_required: bool
    success_criteria: tuple[str, ...]
    task_request: ConversationTaskRequest | None
    assistant_manifest: dict[str, object] | None
    original_objective: str
    messages: tuple[ConversationMessage, ...]
    acquired_information: dict[str, str]
    execution_state: str
    plain_response: str
    technical_response: str
    request_id: str = ""
    turn_id: str = ""
    assistant_id: str = "lco-ai"
    task_relation: str = TaskRelation.NEW_TASK.value
    pending_question_id: str = ""


class ConversationStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def load(self) -> ConversationState | None:
        path = self.root / "current.json"
        if not path.is_file():
            return None
        return ConversationState.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def save(self, state: ConversationState) -> Path:
        path = self.root / "current.json"
        path.write_text(
            json.dumps(state.to_dict(), indent=2, sort_keys=True, ensure_ascii=False),
            encoding="utf-8",
        )
        return path


class ResourceResolver:
    def __init__(
        self,
        workspace: Path,
        resolver: KnownFolderResolver | None = None,
        search_limit: int = 12,
    ) -> None:
        self.workspace = workspace.expanduser().resolve()
        self.resolver = resolver or KnownFolderResolver(home=Path.home())
        self.search_limit = search_limit

    def resolve(self, text: str, attachments: Sequence[str] = ()) -> dict[str, ResourceResolution]:
        resolved: dict[str, ResourceResolution] = {}
        attachment_paths = self._attachment_paths(attachments)
        for path in attachment_paths:
            if path.is_dir():
                key = self._resource_key("folder", path.name or str(path))
                resolved[key] = ResourceResolution(
                    "folder",
                    path.name or str(path),
                    "RESOLVED",
                    (str(path.resolve()),),
                    str(path.resolve()),
                    reason="allegato selezionato",
                )
            elif path.is_file():
                key = self._resource_key("file", path.name)
                resolved[key] = ResourceResolution(
                    "file",
                    path.name,
                    "RESOLVED",
                    (str(path.resolve()),),
                    str(path.resolve()),
                    reason="allegato selezionato",
                )
        explicit_paths = tuple(path for path in self._explicit_paths(text, attachments) if path not in attachment_paths)
        for path in explicit_paths:
            if path.is_dir():
                key = self._resource_key("folder", path.name or str(path))
                confirmation = not self._is_allowed_root(path)
                resolved[key] = ResourceResolution(
                    "folder",
                    path.name or str(path),
                    "RESOLVED",
                    (str(path),),
                    str(path),
                    requires_confirmation=confirmation,
                    reason="path esplicito",
                )
            elif path.is_file():
                key = self._resource_key("file", path.name)
                confirmation = not self._is_allowed_root(path)
                resolved[key] = ResourceResolution(
                    "file",
                    path.name,
                    "RESOLVED",
                    (str(path),),
                    str(path),
                    requires_confirmation=confirmation,
                    reason="path esplicito",
                )
        for location in self._location_hints(text):
            try:
                root = self.resolver.resolve(location)
            except LocalActionError:
                continue
            for resource in self._search_under_root(root, text):
                key = self._resource_key(resource.kind, resource.query)
                resolved[key] = resource
        if "workspace" in text.casefold():
            resolved.setdefault(
                "workspace",
                ResourceResolution("workspace", "workspace", "RESOLVED", (str(self.workspace),), str(self.workspace)),
            )
        return resolved

    def resolve_named_target(self, name: str, *, kind: str = "folder", root_hint: str = "") -> ResourceResolution:
        cleaned = name.strip()
        if not cleaned:
            return ResourceResolution(kind, name, "MISSING", reason="empty query")
        roots = self._roots_for_hint(root_hint)
        lowered = cleaned.casefold()
        matches: list[Path] = []
        try:
            for root in roots:
                if not root.exists():
                    continue
                for candidate in root.iterdir():
                    if kind == "folder" and not candidate.is_dir():
                        continue
                    if kind == "file" and not candidate.is_file():
                        continue
                    if candidate.name.casefold() == lowered:
                        matches.append(candidate)
                if not matches:
                    for candidate in root.rglob("*"):
                        if kind == "folder" and not candidate.is_dir():
                            continue
                        if kind == "file" and not candidate.is_file():
                            continue
                        if candidate.name.casefold() == lowered:
                            matches.append(candidate)
        except OSError:
            return ResourceResolution(kind, cleaned, "MISSING", reason="errore di lettura")
        unique = self._dedupe(matches)
        exact = [path for path in unique if path.name.casefold() == lowered]
        if exact:
            unique = self._dedupe(exact)
        if len(unique) == 1:
            selected = unique[0].resolve()
            confirmation = not self._is_allowed_root(selected)
            return ResourceResolution(
                kind,
                cleaned,
                "RESOLVED" if not confirmation else "CONFIRM",
                (str(selected),),
                str(selected),
                requires_confirmation=confirmation,
                reason="corrispondenza esatta",
            )
        if len(unique) > 1:
            return ResourceResolution(
                kind,
                cleaned,
                "AMBIGUOUS",
                tuple(str(path.resolve()) for path in unique),
                "",
                tuple(str(path.resolve()) for path in unique),
                "più corrispondenze trovate",
            )
        return ResourceResolution(kind, cleaned, "MISSING", reason="nessuna corrispondenza esatta trovata")

    def resolve_single(self, query: str, *, kind: str = "folder", root_hint: str = "") -> ResourceResolution:
        cleaned = query.strip()
        if not cleaned:
            return ResourceResolution(kind, query, "MISSING", reason="empty query")
        roots = self._roots_for_hint(root_hint)
        if root_hint:
            roots = tuple(dict.fromkeys((*roots, *self._roots_for_hint(root_hint))))
        matches: list[Path] = []
        for root in roots:
            matches.extend(self._search_matches(root, cleaned, kind=kind))
        unique = self._dedupe(matches)
        if len(unique) == 1:
            selected = unique[0].resolve()
            confirmation = not self._is_allowed_root(selected)
            status = "RESOLVED" if not confirmation else "CONFIRM"
            reason = "" if not confirmation else "percorso rilevato fuori dal perimetro locale"
            return ResourceResolution(kind, cleaned, status, (str(selected),), str(selected), requires_confirmation=confirmation, reason=reason)
        if len(unique) > 1:
            return ResourceResolution(
                kind,
                cleaned,
                "AMBIGUOUS",
                tuple(str(path.resolve()) for path in unique),
                "",
                tuple(str(path.resolve()) for path in unique),
                "più corrispondenze trovate",
            )
        if self._looks_like_path(cleaned):
            candidate = Path(os.path.expandvars(cleaned)).expanduser()
            if candidate.exists():
                selected = candidate.resolve()
                confirmation = not self._is_allowed_root(selected)
                return ResourceResolution(kind, cleaned, "RESOLVED", (str(selected),), str(selected), requires_confirmation=confirmation, reason="path esplicito")
            return ResourceResolution(kind, cleaned, "MISSING", reason="path non trovato")
        return ResourceResolution(kind, cleaned, "MISSING", reason="nessuna corrispondenza trovata")

    def _roots_for_hint(self, hint: str) -> tuple[Path, ...]:
        roots: list[Path] = [self.workspace]
        lowered = hint.casefold()
        if "desktop" in lowered:
            try:
                roots.insert(0, self.resolver.resolve("desktop"))
            except LocalActionError:
                pass
        if any(token in lowered for token in ("documenti", "documents")):
            try:
                roots.insert(0, self.resolver.resolve("documents"))
            except LocalActionError:
                pass
        if "download" in lowered:
            try:
                roots.insert(0, self.resolver.resolve("downloads"))
            except LocalActionError:
                pass
        return tuple(dict.fromkeys(path.resolve() for path in roots if path.exists()))

    def _location_hints(self, text: str) -> tuple[str, ...]:
        lowered = text.casefold()
        hints: list[str] = []
        for location in ("desktop", "documents", "downloads", "workspace"):
            if location in lowered:
                hints.append(location)
        return tuple(hints)

    @staticmethod
    def _target_name(text: str) -> str:
        match = re.search(r"\b(?:chiamata|chiamato|nome|called|named)\s+([^\n\r;,.]+)", text, re.I)
        if match:
            return match.group(1).strip()
        return ""

    def _search_under_root(self, root: Path, text: str) -> list[ResourceResolution]:
        lowered = text.casefold()
        signals = [token for token in re.split(r"[\s,;:]+", lowered) if len(token) >= 3]
        matches = self._search_matches(root, text, kind="folder")
        if not matches:
            matches = self._search_matches(root, text, kind="file")
        if signals:
            for token in signals:
                matches.extend(self._search_matches(root, token, kind="folder"))
                matches.extend(self._search_matches(root, token, kind="file"))
        unique = self._dedupe(matches)
        if len(unique) == 1:
            selected = unique[0].resolve()
            confirmation = not self._is_allowed_root(selected)
            return [
                ResourceResolution(
                    "folder" if selected.is_dir() else "file",
                    selected.name,
                    "RESOLVED",
                    (str(selected),),
                    str(selected),
                    requires_confirmation=confirmation,
                    reason="corrispondenza unica",
                )
            ]
        if len(unique) > 1:
            return [
                ResourceResolution(
                    "folder" if unique[0].is_dir() else "file",
                    unique[0].name,
                    "AMBIGUOUS",
                    tuple(str(item.resolve()) for item in unique),
                    "",
                    tuple(str(item.resolve()) for item in unique),
                    "più corrispondenze trovate",
                )
            ]
        return []

    def _search_matches(self, root: Path, query: str, *, kind: str) -> list[Path]:
        if not root.exists():
            return []
        lowered = query.casefold()
        items: list[Path] = []
        try:
            for candidate in root.iterdir():
                if len(items) >= self.search_limit:
                    break
                if kind == "folder" and not candidate.is_dir():
                    continue
                if kind == "file" and not candidate.is_file():
                    continue
                name = candidate.name.casefold()
                if lowered == name or lowered in name or name in lowered:
                    items.append(candidate)
            if not items:
                depth = 0
                for candidate in root.rglob("*"):
                    if len(items) >= self.search_limit or depth >= self.search_limit * 2:
                        break
                    depth += 1
                    if kind == "folder" and not candidate.is_dir():
                        continue
                    if kind == "file" and not candidate.is_file():
                        continue
                    name = candidate.name.casefold()
                    if lowered == name or lowered in name or name in lowered:
                        items.append(candidate)
        except OSError:
            return []
        return items

    @staticmethod
    def _dedupe(items: Iterable[Path]) -> list[Path]:
        unique: list[Path] = []
        seen: set[str] = set()
        for item in items:
            key = str(item.resolve())
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    @staticmethod
    def _explicit_paths(text: str, attachments: Sequence[str]) -> tuple[Path, ...]:
        candidates: list[Path] = []
        for item in attachments:
            try:
                path = Path(item).expanduser()
            except (TypeError, ValueError):
                continue
            if path.exists():
                candidates.append(path)
        path_pattern = re.compile(r"(?:[A-Za-z]:\\|\\\\)[^<>\n\r\"|?*]+")
        for raw in path_pattern.findall(text):
            candidate = Path(os.path.expandvars(raw.rstrip(".,;)")))
            if candidate.exists():
                candidates.append(candidate)
        return tuple(dict.fromkeys(candidate.resolve() for candidate in candidates))

    @staticmethod
    def _attachment_paths(attachments: Sequence[str]) -> tuple[Path, ...]:
        candidates: list[Path] = []
        for item in attachments:
            try:
                path = Path(item).expanduser()
            except (TypeError, ValueError):
                continue
            if path.exists():
                candidates.append(path.resolve())
        return tuple(dict.fromkeys(candidates))

    @staticmethod
    def _looks_like_path(text: str) -> bool:
        return bool(re.search(r"(?:[A-Za-z]:\\|\\\\|/)", text))

    def _resource_key(self, kind: str, query: str) -> str:
        return f"{kind}:{query.casefold().strip()}"

    def _is_allowed_root(self, path: Path) -> bool:
        allowed_roots = {
            self.workspace,
            self.workspace / ".lco-actions",
        }
        for location in ("desktop", "documents", "downloads"):
            try:
                allowed_roots.add(self.resolver.resolve(location))
            except LocalActionError:
                continue
        resolved = path.resolve()
        return any(self._relative_to(resolved, root.resolve()) for root in allowed_roots if root.exists())

    @staticmethod
    def _relative_to(path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
            return True
        except ValueError:
            return False


def build_conversation_prompt(
    state: ConversationState,
    message: str,
    history: Sequence[ConversationMessage],
    resolved: dict[str, ResourceResolution],
) -> str:
    lines = [
        "You are LCO AI. Return ONLY JSON.",
        "Understand the current turn before proposing actions. Preserve an active task when the user asks an informational question.",
        "A short answer may resolve the pending question; never turn 'creala', 'quella' or 'la prima' into an unrelated task.",
        f"Supported intents: {', '.join(SUPPORTED_INTENTS)}",
        f"Supported task relations: {', '.join(item.value for item in TaskRelation)}",
        "JSON schema:",
        "{",
        '  "language": "it",',
        '  "task_relation": "NEW_TASK",',
        '  "intent": "...",',
        '  "user_facing_answer": "...",',
        '  "task_summary": "...",',
        '  "active_task_action": "...",',
        '  "pending_question_action": "...",',
        '  "referenced_object": "...",',
        '  "entities": {},',
        '  "missing_information": [],',
        '  "actions": [],',
        '  "required_capabilities": [],',
        '  "skill_query": "",',
        '  "confirmation_required": false,',
        '  "success_criteria": [],',
        '  "should_preserve_active_task": true,',
        '  "next_question": null',
        "}",
        f"Original objective: {state.original_objective or message}",
        f"Active resource: {state.active_resource_type or 'none'} | {state.active_resource_name or 'none'} | {state.active_resource_path or 'none'}",
        f"Active task: {state.active_task or 'none'}",
        f"Active task id: {state.active_task_id or 'none'}",
        f"Deterministic task relation: {state.task_relation}",
        f"Pending question: {state.pending_question.original_question if state.pending_question and not state.pending_question.resolved else 'none'}",
        f"Allowed follow-ups: {', '.join(state.allowed_follow_ups) or 'none'}",
        "Conversation history:",
    ]
    lines.extend(f"- {item.role}: {item.content}" for item in history[-8:])
    lines.append("Resolved resources:")
    if resolved:
        lines.extend(
            f"- {key}: {json.dumps(value.as_dict(), ensure_ascii=False, sort_keys=True)}"
            for key, value in resolved.items()
        )
    else:
        lines.append("- none")
    lines.append(
        "All user-visible fields (user_facing_answer and next_question) MUST be in Italian "
        "when the user writes in Italian. Never expose internal English notes. "
        "Greetings and capability questions such as 'cosa sai fare' are general chat: "
        "answer directly and do not ask for a project type. "
        "Ask exactly one question only when execution truly lacks required information; "
        "otherwise next_question must be null. Use real worker names only. "
        "For informational questions answer the question and preserve the pending task. "
        "For 'fammi un esempio' provide a new concrete example based on the previous answer. "
        "Keep the answer grounded in the conversation."
    )
    return "\n".join(lines)


class IntentCompiler:
    """Compile a user message and conversation history into a typed JSON intent."""

    _SUPPORTED_TEXT_SUFFIXES = {
        ".txt",
        ".md",
        ".markdown",
        ".csv",
        ".json",
        ".py",
        ".ini",
        ".cfg",
        ".toml",
        ".yaml",
        ".yml",
        ".xml",
        ".html",
        ".htm",
        ".log",
    }

    _INTENT_KEYWORDS: tuple[tuple[ConversationIntent, tuple[str, ...]], ...] = (
        (ConversationIntent.CREATE_AGENT, ("crea un assistente", "crea assistente", "nuovo assistente", "agent builder", "assistente")),
        (ConversationIntent.CODING_TASK, ("crea un sito", "crea il sito", "sito vetrina", "applicazione web", "progetto web")),
        (ConversationIntent.OPEN_APPLICATION, ("mi apri", "apri ", "avvia ", "lancia ", "apertura", "browser", "chrome", "edge", "firefox")),
        (ConversationIntent.WEB_SEARCH, ("fammi una ricerca", "cerca online", "cerca su internet", "vai sul web", "vai su internet", "ricerca web")),
        (ConversationIntent.COMPARE_DOCUMENTS, ("confronta", "compar", "metti a confronto", "diff")),
        (ConversationIntent.INSPECT_FILES, ("file", "documenti", "contenuto", "leggi i file", "analizza i file")),
        (ConversationIntent.CREATE_DOCUMENT, ("crea", "scrivi", "salva", "genera", "documento")),
        (ConversationIntent.ORGANIZE_FILES, ("organizza", "sposta", "rinomina", "ordina", "riordina", "copia")),
        (ConversationIntent.ANALYZE_ARCHIVE, ("archivio", "zip", "rar", "7z", "tar")),
        (ConversationIntent.INSPECT_PROJECT, ("progetto", "workspace", "cartella progetto", "analizza il progetto", "repo map")),
        (ConversationIntent.INSPECT_FOLDER, ("cartella", "directory", "elenca", "controlla", "ispeziona", "verifica")),
        (ConversationIntent.CODING_TASK, ("sviluppatore", "codice", "repo", "repository", "funzione", "classe", "test", "bug", "progetto ifep", "correggi", "debug")),
        (ConversationIntent.GENERAL_CHAT, ("ciao", "salve", "buongiorno", "buonasera", "come stai", "cosa sai fare", "chi sei")),
    )

    _WORKER_MAP: dict[str, tuple[str, ...]] = {
        ConversationIntent.OPEN_APPLICATION.value: ("browser_reader", "OPEN_PUBLIC_URL"),
        ConversationIntent.WEB_SEARCH.value: ("browser_reader", "SEARCH_WEB", "OPEN_PUBLIC_URL", "READ_PUBLIC_PAGE"),
        ConversationIntent.INSPECT_FOLDER.value: ("local_filesystem", "LIST_DIRECTORY"),
        ConversationIntent.INSPECT_FILES.value: ("local_filesystem", "LIST_DIRECTORY", "READ_TEXT_FILE"),
        ConversationIntent.COMPARE_DOCUMENTS.value: ("documents_worker", "READ_TEXT_FILE", "compare_documents"),
        ConversationIntent.CREATE_DOCUMENT.value: ("documents_worker", "CREATE_MARKDOWN", "CREATE_CSV", "CREATE_NOTE", "CREATE_TEXT_FILE"),
        ConversationIntent.ORGANIZE_FILES.value: ("local_filesystem", "COPY_FILE", "MOVE_FILE", "RENAME_FILE"),
        ConversationIntent.ANALYZE_ARCHIVE.value: ("local_filesystem", "READ_TEXT_FILE", "LIST_DIRECTORY"),
        ConversationIntent.INSPECT_PROJECT.value: ("coding_agent_runtime", "repo_map", "git_status", "git_diff", "pytest"),
        ConversationIntent.CREATE_AGENT.value: ("agent_builder", "show_status", "run_diagnostics", "create_agent"),
        ConversationIntent.CODING_TASK.value: ("coding_agent_runtime", "repo_map", "git_status", "pytest", "ruff", "mypy", "compileall"),
        ConversationIntent.GENERAL_CHAT.value: ("lco_ai",),
    }

    def __init__(self, provider: Any | None = None) -> None:
        self.provider = provider

    def compile(
        self,
        *,
        state: ConversationState,
        message: str,
        resolver: ResourceResolver,
        attachments: Sequence[str] = (),
    ) -> CompiledIntent:
        history = tuple(state.messages + [ConversationMessage("user", message)])
        lowered_message = message.casefold().strip()
        message_entities = self._infer_entities(message, {})
        reuse_context = self._should_reuse_context(lowered_message, state)
        active_resource = self._resource_from_state(state) if reuse_context else None
        follow_up = self._follow_up_context(lowered_message, state, message_entities) if reuse_context else {}
        prompt_state = state
        prompt_history = history
        if not reuse_context and not follow_up:
            prompt_state = ConversationState(conversation_id=state.conversation_id)
            prompt_state.original_objective = clean = message.strip()
            prompt_state.messages = [ConversationMessage("user", clean)]
            prompt_history = tuple(prompt_state.messages)
        if follow_up and active_resource is not None:
            resolved = {resolver._resource_key(active_resource.kind, active_resource.query): active_resource}
            message_entities = self._merge_follow_up_entities(message_entities, follow_up, active_resource)
        else:
            search_text = message
            target_name = state.acquired_information.get("target_name", "").strip() or str(message_entities.get("target_name", "")).strip()
            location_hints = any(word in lowered_message for word in ("cartella", "folder", "directory", "desktop", "documenti", "documents", "workspace", "downloads"))
            # Prefer an exact child of an explicitly attached directory over a fuzzy desktop search.
            requested = resolver._target_name(message) or target_name
            attached_matches = [
                child for folder in resolver._attachment_paths(attachments)
                if folder.is_dir() and requested and Path(requested).name == requested
                and requested not in (".", "..")
                for child in [folder / requested]
                if child.is_dir() and child.resolve().parent == folder
            ] if location_hints else []
            if len(attached_matches) == 1:
                resolved = resolver.resolve("", (str(attached_matches[0]),))
            elif target_name and location_hints:
                focused = resolver.resolve_named_target(target_name, kind="folder", root_hint=lowered_message)
                if focused.status != "MISSING":
                    resolved = {resolver._resource_key(focused.kind, focused.query): focused}
                else:
                    resolved = resolver.resolve(message, attachments)
            elif reuse_context:
                if target_name and len(lowered_message.split()) <= 8:
                    focused = resolver.resolve_named_target(target_name, kind="folder", root_hint=lowered_message)
                    if focused.status != "MISSING":
                        resolved = {resolver._resource_key(focused.kind, focused.query): focused}
                    else:
                        resolved = resolver.resolve(" ".join(item.content for item in history), attachments)
                else:
                    resolved = resolver.resolve(" ".join(item.content for item in history), attachments)
            else:
                resolved = resolver.resolve(search_text, attachments)
        planned_name = str(message_entities.get("target_name", "")).strip() or state.acquired_information.get("target_name", "").strip()
        creation_evidence = " ".join(
            [state.original_objective]
            + [
                str(value)
                for key, value in state.acquired_information.items()
                if key not in {"last_message", "target_name"}
            ]
        ).casefold()
        if (
            planned_name
            and not any(item.selected for item in resolved.values())
            and any(marker in creation_evidence for marker in ("crea", "nuova cartella", "nuovo workspace"))
        ):
            candidate = (resolver.workspace / planned_name).resolve()
            try:
                candidate.relative_to(resolver.workspace)
            except ValueError:
                pass
            else:
                planned = ResourceResolution(
                    "folder",
                    planned_name,
                    "RESOLVED",
                    (str(candidate),),
                    str(candidate),
                    requires_confirmation=True,
                    reason="creazione pianificata nel workspace autorizzato",
                )
                resolved = {resolver._resource_key(planned.kind, planned.query): planned}
                message_entities["target_name"] = planned_name
        compiled = self._provider_compile(prompt_state, message, prompt_history, resolved)
        if compiled is None:
            compiled = self._fallback_compile(
                prompt_state,
                message,
                prompt_history,
                resolved,
                entities_override=message_entities,
                follow_up=follow_up,
            )
        return self._post_process(compiled, state, resolved, history)

    @staticmethod
    def _follow_up_context(
        text: str,
        state: ConversationState,
        entities: dict[str, Any] | None = None,
    ) -> dict[str, str]:
        lowered = text.casefold().strip()
        entities = entities or {}
        if IntentCompiler._is_general_chat(lowered) or IntentCompiler._is_new_task(lowered):
            return {}
        active_path = state.active_resource_path.strip() or next(
            (
                str(item.get("selected", "")).strip()
                for items in state.resources.values()
                for item in items
                if isinstance(item, dict) and str(item.get("selected", "")).strip()
            ),
            "",
        )
        if not active_path:
            return {}
        active_name = state.active_resource_name.strip() or Path(active_path).name
        if not lowered or lowered in {"boh", "bho", "non so", "non saprei", "ok", "va bene", "continua", "prosegui", "avanti"}:
            return {
                "intent": state.intent or ConversationIntent.INSPECT_FOLDER.value,
                "follow_up_intent": "continue_previous_task",
                "scope": "active_resource",
                "target_path": active_path,
                "target_name": active_name,
            }
        lowered_keywords = {
            "describe_files": ("descrivimi i file", "descrivi i file", "mostra i file", "riassumi i file", "elenca i file"),
            "inspect_file_contents": ("leggi il file", "apri il file", "mostra il contenuto", "contenuto del file", "inspect file"),
            "summarize_files": ("riassumi", "sintetizza", "sintesi", "summary"),
            "find_duplicates": ("trova duplicati", "duplicati"),
            "find_errors": ("trova errori", "errori"),
            "generate_report": ("genera rapporto", "fammi un rapporto", "report"),
            "inspect_selected_file": ("controlla questo file", "analizza questo file", "esamina il file"),
            "continue_previous_task": ("continua", "prosegui", "avanti", "riprendi"),
        }
        for follow_up, keywords in lowered_keywords.items():
            if any(keyword in lowered for keyword in keywords):
                if follow_up in {"describe_files", "summarize_files", "find_duplicates", "find_errors", "generate_report"}:
                    intent = ConversationIntent.INSPECT_FOLDER.value
                elif follow_up in {"inspect_file_contents", "inspect_selected_file"}:
                    intent = ConversationIntent.INSPECT_FILES.value if state.active_resource_type == "file" else ConversationIntent.INSPECT_FOLDER.value
                elif follow_up == "continue_previous_task" and state.intent in SUPPORTED_INTENTS:
                    intent = state.intent
                else:
                    intent = state.intent or ConversationIntent.INSPECT_FOLDER.value
                return {
                    "intent": intent,
                    "follow_up_intent": follow_up,
                    "scope": "selected_file" if state.active_resource_type == "file" else "direct_children_or_previous_listing",
                    "target_path": active_path,
                    "target_name": active_name,
                }
        if len(lowered.split()) <= 3:
            return {
                "intent": state.intent or ConversationIntent.INSPECT_FOLDER.value,
                "follow_up_intent": "continue_previous_task",
                "scope": "active_resource",
                "target_path": active_path,
                "target_name": active_name,
            }
        return {}

    @staticmethod
    def _is_general_chat(text: str) -> bool:
        lowered = text.casefold().strip()
        if not lowered:
            return True
        return any(
            keyword in lowered
            for keyword in (
                "ciao",
                "salve",
                "buongiorno",
                "buonasera",
                "come stai",
                "cosa sai fare",
                "cosa puoi fare",
                "come mi puoi aiutare",
                "come puoi aiutarmi",
                "chi sei",
            )
        )

    @staticmethod
    def _general_chat_response(text: str) -> str:
        lowered = text.casefold()
        if any(
            phrase in lowered
            for phrase in (
                "cosa sai fare",
                "cosa puoi fare",
                "come mi puoi aiutare",
                "come puoi aiutarmi",
            )
        ):
            return (
                "Certo, su un progetto locale posso analizzare la struttura e il codice, "
                "individuare errori riproducibili, proporre modifiche, eseguire test, "
                "controllare i risultati e preparare documentazione. Le operazioni che "
                "modificano file o usano il browser vengono mostrate prima dell'avvio e "
                "sono considerate concluse solo dopo una verifica concreta."
            )
        return (
            "Ciao! Sono LCO AI. Posso aiutarti a comprendere un progetto locale, "
            "analizzare file e codice, preparare un piano oppure eseguire un'attività "
            "controllata con verifica del risultato."
        )

    @staticmethod
    def _informational_response(text: str, state: ConversationState) -> str:
        lowered = text.casefold()
        if "risorsa" in lowered:
            return (
                "In LCO una risorsa è ciò su cui lavorare: per esempio una cartella, "
                "un file, un progetto o una pagina web. La richiesta precedente resta in attesa; "
                "quando vuoi puoi rispondere alla domanda già aperta."
            )
        if "cartella di progetto" in lowered:
            return (
                "La cartella di progetto è lo spazio autorizzato che contiene i file del lavoro. "
                "LCO limita lì le modifiche e conserva la domanda precedente finché non rispondi."
            )
        subject = state.pending_question.referenced_object if state.pending_question else "il termine"
        return f"Ti spiego {subject} senza interrompere il lavoro. La domanda precedente rimane disponibile quando vuoi continuare."

    @staticmethod
    def _contextual_follow_up_response(text: str, state: ConversationState, default: str) -> str:
        lowered = text.casefold()
        if "esempio" in lowered:
            return (
                "Per esempio, puoi chiedermi di controllare una cartella di progetto: "
                "la individuo, leggo solo i file pertinenti, segnalo eventuali problemi, "
                "eseguo i controlli consentiti e concludo soltanto dopo aver verificato il risultato."
            )
        if "spieg" in lowered:
            return (
                "In pratica separo comprensione, azione e verifica: prima chiarisco l'obiettivo, "
                "poi uso soltanto gli strumenti autorizzati e infine controllo prove concrete."
            )
        if "verif" in lowered:
            return (
                "Verifico con evidenze indipendenti dall'azione: stato osservato, file o URL effettivi, "
                "test eseguiti e assenza di errori. Una semplice dichiarazione non basta."
            )
        return default or state.last_summary

    @staticmethod
    def _looks_english(value: object) -> bool:
        text = str(value or "").casefold().strip()
        if not text:
            return False
        markers = (
            " i need ",
            " you ",
            " what ",
            " which ",
            " project ",
            " information ",
            " please ",
            " can ",
            " user ",
            " the ",
        )
        padded = f" {text} "
        return sum(marker in padded for marker in markers) >= 2

    @staticmethod
    def _is_web_search(text: str) -> bool:
        lowered = text.casefold().strip()
        return any(
            keyword in lowered
            for keyword in (
                "fammi una ricerca",
                "cerca online",
                "cerca su internet",
                "vai sul web",
                "vai su internet",
                "ricerca web",
                "fai una ricerca",
                "cerca ",
                "trova ",
                "cerca informazioni",
                "cerca notizie",
                "wikipedia",
                "wiki",
            )
        )

    @staticmethod
    def _is_open_application(text: str) -> bool:
        lowered = text.casefold().strip()
        return any(
            keyword in lowered
            for keyword in (
                "mi apri",
                "apri ",
                "avvia ",
                "lancia ",
                "browser",
                "chrome",
                "edge",
                "firefox",
                "internet",
                "apri il browser",
                "apri browser",
                "apri chrome",
                "aprimi",
            )
        )

    @staticmethod
    def _is_new_task(text: str) -> bool:
        return IntentCompiler._is_general_chat(text) or IntentCompiler._is_web_search(text) or IntentCompiler._is_open_application(text)

    def _should_reuse_context(self, text: str, state: ConversationState) -> bool:
        if state.task_relation in {
            TaskRelation.SAME_TASK.value,
            TaskRelation.RELATED_FOLLOWUP.value,
            TaskRelation.ANSWER_TO_PENDING_QUESTION.value,
            TaskRelation.INFORMATIONAL_QUESTION.value,
            TaskRelation.CONFIRMATION.value,
            TaskRelation.CORRECTION.value,
            TaskRelation.RESUME_PREVIOUS_TASK.value,
        } and (state.active_task_id or state.intent or state.pending_question):
            return True
        if not state.active_resource_path.strip() and not state.intent:
            return False
        if self._is_new_task(text):
            return False
        if state.asked_questions:
            return True
        lowered = text.casefold().strip()
        follow_up_words = (
            "continua",
            "prosegui",
            "avanti",
            "riprendi",
            "descrivimi",
            "descrivi",
            "approfondisci",
            "secondo",
            "quello",
            "questa",
            "questo",
            "quel",
            "quella",
            "stesso",
            "altri",
            "altro",
            "seguenti",
            "ancora",
            "file",
            "documenti",
            "cartella",
            "cartelle",
            "sopra",
            "prima",
            "dopo",
        )
        if any(keyword in lowered for keyword in follow_up_words):
            return True
        return len(lowered.split()) <= 4 and bool(state.active_resource_path.strip())

    @staticmethod
    def _merge_follow_up_entities(
        entities: dict[str, Any],
        follow_up: dict[str, str],
        active_resource: ResourceResolution,
    ) -> dict[str, Any]:
        merged = dict(entities)
        merged.setdefault("follow_up_intent", follow_up.get("follow_up_intent", "continue_previous_task"))
        merged.setdefault("scope", follow_up.get("scope", "active_resource"))
        merged.setdefault("target_path", follow_up.get("target_path", active_resource.selected))
        merged.setdefault("target_name", follow_up.get("target_name", active_resource.query))
        merged.setdefault("active_resource_type", active_resource.kind)
        return merged

    def _resource_from_state(self, state: ConversationState) -> ResourceResolution | None:
        active_path = state.active_resource_path.strip()
        active_name = state.active_resource_name.strip()
        active_type = state.active_resource_type.strip()
        if active_path:
            path = Path(active_path)
            if path.exists():
                kind = active_type or ("folder" if path.is_dir() else "file")
                name = active_name or path.name
                return ResourceResolution(kind, name, "RESOLVED", (str(path.resolve()),), str(path.resolve()), reason="risorsa attiva")
        for kind, items in state.resources.items():
            for item in items:
                selected = str(item.get("selected", "")).strip()
                if not selected:
                    continue
                path = Path(selected)
                if not path.exists():
                    continue
                resource_kind = str(item.get("kind", kind)).strip() or kind
                query = str(item.get("query", path.name)).strip() or path.name
                return ResourceResolution(resource_kind, query, "RESOLVED", (str(path.resolve()),), str(path.resolve()), reason="risorsa attiva")
        return None

    def _provider_compile(
        self,
        state: ConversationState,
        message: str,
        history: Sequence[ConversationMessage],
        resolved: dict[str, ResourceResolution],
    ) -> dict[str, Any] | None:
        if self.provider is None:
            return None
        prompt = build_conversation_prompt(state, message, history, resolved)
        generate_structured = getattr(self.provider, "generate_structured", None)
        for attempt in range(2):
            current_prompt = prompt
            if attempt:
                current_prompt = (
                    "Correggi la risposta precedente. Restituisci soltanto un oggetto JSON "
                    "con intent, task_relation, user_facing_answer, actions, "
                    "required_capabilities, confirmation_required, success_criteria e next_question.\n"
                    + prompt
                )
            try:
                if callable(generate_structured):
                    try:
                        text = generate_structured(
                            current_prompt,
                            {"num_predict": 256, "temperature": 0.1},
                            request_id=state.current_request_id,
                        )
                    except TypeError:
                        try:
                            text = generate_structured(current_prompt, request_id=state.current_request_id)
                        except TypeError:
                            text = generate_structured(current_prompt)
                else:
                    text = self.provider.generate(current_prompt)
                data = json.loads(text)
                if isinstance(data, dict):
                    normalized = self._normalize_provider_payload(data)
                    if normalized is not None:
                        return normalized
            except (ProviderUnavailableError, TypeError, ValueError, json.JSONDecodeError):
                continue
        return None

    @staticmethod
    def _normalize_provider_payload(data: dict[str, Any]) -> dict[str, Any] | None:
        intent = str(data.get("intent", "")).strip()
        if intent not in SUPPORTED_INTENTS:
            return None
        relation = str(data.get("task_relation", TaskRelation.SAME_TASK.value)).strip().upper()
        if relation not in {item.value for item in TaskRelation}:
            return None
        answer = str(data.get("user_facing_answer", data.get("plain_summary", ""))).strip()
        if not answer:
            return None
        actions = data.get("actions", data.get("proposed_actions", []))
        capabilities = data.get("required_capabilities", data.get("capabilities_required", []))
        if not isinstance(actions, list) or not all(isinstance(item, dict) for item in actions):
            return None
        if not isinstance(capabilities, list):
            return None
        entities = dict(data.get("entities", {})) if isinstance(data.get("entities"), dict) else {}
        for key in ("active_task_action", "pending_question_action", "referenced_object", "skill_query"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                entities[key] = value.strip()
        return {
            "intent": intent,
            "task_relation": relation,
            "entities": entities,
            "missing_information": data.get("missing_information", []),
            "capabilities_required": capabilities,
            "proposed_actions": actions,
            "write_required": bool(data.get("write_required", False)),
            "confirmation_required": bool(data.get("confirmation_required", False)),
            "success_criteria": data.get("success_criteria", []),
            "next_question": data.get("next_question"),
            "plain_summary": answer,
            "technical_summary": "risposta strutturata validata",
            "worker": str(data.get("worker", "")).strip(),
            "should_preserve_active_task": bool(data.get("should_preserve_active_task", True)),
        }

    def _fallback_compile(
        self,
        state: ConversationState,
        message: str,
        history: Sequence[ConversationMessage],
        resolved: dict[str, ResourceResolution],
        *,
        entities_override: dict[str, Any] | None = None,
        follow_up: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        current_text = message.casefold()
        full_text = " ".join(item.content for item in history).casefold()
        intent = self._infer_intent(current_text, state)
        entities = dict(entities_override or self._infer_entities(full_text, resolved))
        if follow_up:
            entities.update({k: v for k, v in follow_up.items() if isinstance(v, str) and v.strip()})
        missing = self._missing_information(intent, resolved, current_text)
        questions = self._question_for(intent, resolved, missing, full_text, entities)
        write_required = intent in {
            ConversationIntent.CREATE_DOCUMENT.value,
            ConversationIntent.ORGANIZE_FILES.value,
            ConversationIntent.CREATE_AGENT.value,
            ConversationIntent.DEVELOPER_TASK.value,
        }
        confirmation_required = write_required or any(item.requires_confirmation for item in resolved.values())
        proposed_actions = self._proposed_actions(intent, resolved, entities, confirmation_required)
        worker = self._worker_for(intent)
        success = self._success_criteria(intent, resolved)
        summary = self._plain_summary(intent, resolved, entities, write_required, confirmation_required)
        technical_summary = self._technical_summary(intent, resolved, missing, worker)
        return {
            "intent": intent,
            "entities": entities,
            "resolved_resources": {name: resource.as_dict() for name, resource in resolved.items()},
            "missing_information": list(missing),
            "capabilities_required": list(self._capabilities_for(intent)),
            "proposed_actions": proposed_actions,
            "write_required": write_required,
            "confirmation_required": confirmation_required,
            "success_criteria": list(success),
            "next_question": questions,
            "plain_summary": summary,
            "technical_summary": technical_summary,
            "worker": worker,
        }

    def _post_process(
        self,
        data: dict[str, Any],
        state: ConversationState,
        resolved: dict[str, ResourceResolution],
        history: Sequence[ConversationMessage],
    ) -> CompiledIntent:
        current_text = str(next((item.content for item in reversed(history) if item.role == "user"), "")).casefold()
        relation = str(data.get("task_relation", state.task_relation or TaskRelation.SAME_TASK.value)).strip().upper()
        if relation not in {item.value for item in TaskRelation}:
            relation = state.task_relation or TaskRelation.SAME_TASK.value
        # The stateful resolver sees the real pending question and active task.
        # A model response may enrich an ambiguous SAME_TASK, but it must not
        # overwrite a stronger relation established from that state.
        canonical_relation = state.task_relation.strip().upper()
        if canonical_relation in {item.value for item in TaskRelation} and canonical_relation != TaskRelation.SAME_TASK.value:
            relation = canonical_relation
        provider_validated = str(data.get("technical_summary", "")) == "risposta strutturata validata"
        intent = str(data.get("intent", "")).strip() or self._infer_intent(current_text, state)
        if self._is_general_chat(current_text):
            intent = ConversationIntent.GENERAL_CHAT.value
        elif self._is_open_application(current_text) and not self._is_web_search(current_text):
            intent = ConversationIntent.OPEN_APPLICATION.value
        elif self._is_web_search(current_text):
            intent = ConversationIntent.WEB_SEARCH.value
        elif intent not in SUPPORTED_INTENTS:
            intent = self._infer_intent(current_text, state)
        entities = dict(data.get("entities", {})) if isinstance(data.get("entities", {}), dict) else {}
        follow_up_intent = str(entities.get("follow_up_intent", "")).strip()
        if intent == ConversationIntent.WEB_SEARCH.value and not str(entities.get("query", "")).strip():
            query = str(entities.get("target_name", "")).strip()
            if not query:
                query = self._query_from_text(current_text)
            if query:
                entities["query"] = query
        active_resource_kind = next(
            (
                str(getattr(resource, "kind", "")).strip()
                for resource in resolved.values()
                if str(getattr(resource, "selected", "")).strip()
            ),
            "",
        )
        active_resource_query = next(
            (
                str(getattr(resource, "query", "")).strip()
                for resource in resolved.values()
                if str(getattr(resource, "selected", "")).strip()
                and str(getattr(resource, "query", "")).strip()
            ),
            "",
        )
        if active_resource_query:
            entities["target_name"] = active_resource_query
        if follow_up_intent in {"describe_files", "summarize_files", "find_duplicates", "find_errors", "generate_report", "continue_previous_task"}:
            if active_resource_kind in {"folder", "workspace"}:
                intent = ConversationIntent.INSPECT_FOLDER.value
        elif follow_up_intent in {"inspect_file_contents", "inspect_selected_file"}:
            if active_resource_kind == "file":
                intent = ConversationIntent.INSPECT_FILES.value
            elif active_resource_kind in {"folder", "workspace"}:
                intent = ConversationIntent.INSPECT_FOLDER.value
        if follow_up_intent == "continue_previous_task" and state.intent in SUPPORTED_INTENTS:
            intent = state.intent
        missing = tuple(str(item) for item in data.get("missing_information", []) if str(item).strip())
        capabilities = tuple(dict.fromkeys(str(item) for item in data.get("capabilities_required", []) if str(item).strip()))
        write_required = bool(data.get("write_required", intent in {"create_document", "organize_files", "create_agent", "developer_task"}))
        confirmation_required = bool(data.get("confirmation_required", write_required or any(item.requires_confirmation for item in resolved.values())))
        success_criteria = tuple(str(item).strip() for item in data.get("success_criteria", []) if str(item).strip())
        next_question = self._single_question(data.get("next_question"))
        if intent == ConversationIntent.WEB_SEARCH.value and str(entities.get("query", "")).strip():
            missing = tuple(item for item in missing if item != "dominio o URL pubblico")
            next_question = ""
        if missing and not next_question:
            next_question = self._question_for(
                intent,
                resolved,
                missing,
                current_text,
                entities,
            )
        proposed_actions = tuple(item for item in data.get("proposed_actions", []) if isinstance(item, dict))
        worker = str(data.get("worker", "")).strip() or self._worker_for(intent)
        plain_summary = str(data.get("plain_summary", "")).strip() or self._plain_summary(intent, resolved, entities, write_required, confirmation_required)
        technical_summary = str(data.get("technical_summary", "")).strip() or self._technical_summary(intent, resolved, missing, worker)
        if relation in {
            TaskRelation.ANSWER_TO_PENDING_QUESTION.value,
            TaskRelation.INFORMATIONAL_QUESTION.value,
            TaskRelation.CONFIRMATION.value,
            TaskRelation.CORRECTION.value,
            TaskRelation.RELATED_FOLLOWUP.value,
            TaskRelation.RESUME_PREVIOUS_TASK.value,
        } and state.intent in SUPPORTED_INTENTS and intent in {
            ConversationIntent.CLARIFY.value,
            ConversationIntent.CREATE_DOCUMENT.value,
        }:
            intent = state.intent
        if intent == ConversationIntent.GENERAL_CHAT.value:
            missing = ()
            capabilities = ()
            proposed_actions = ()
            write_required = False
            confirmation_required = False
            success_criteria = ("risposta utile e naturale in italiano",)
            next_question = ""
            worker = "conversation"
            if not provider_validated or self._looks_english(plain_summary):
                plain_summary = self._general_chat_response(current_text)
            technical_summary = "intent=chat; worker=conversation; nessuna azione operativa"
        elif self._looks_english(next_question):
            next_question = self._question_for(
                intent,
                resolved,
                missing,
                current_text,
                entities,
            ) or "Puoi indicarmi l'informazione necessaria per continuare?"
        if self._looks_english(plain_summary):
            plain_summary = self._plain_summary(
                intent,
                resolved,
                entities,
                write_required,
                confirmation_required,
            )
        if follow_up_intent:
            proposed_actions = self._proposed_actions(intent, resolved, entities, confirmation_required)
            write_required = intent in {
                ConversationIntent.CREATE_DOCUMENT.value,
                ConversationIntent.ORGANIZE_FILES.value,
                ConversationIntent.CREATE_AGENT.value,
                ConversationIntent.DEVELOPER_TASK.value,
            }
            confirmation_required = write_required or any(item.requires_confirmation for item in resolved.values())
            success_criteria = self._success_criteria(intent, resolved)
            if not provider_validated:
                plain_summary = self._plain_summary(intent, resolved, entities, write_required, confirmation_required)
            technical_summary = self._technical_summary(intent, resolved, missing, worker)
        if relation == TaskRelation.INFORMATIONAL_QUESTION.value:
            missing = ()
            next_question = ""
            proposed_actions = ()
            write_required = False
            confirmation_required = False
            if not provider_validated:
                plain_summary = self._informational_response(current_text, state)
            technical_summary = "domanda informativa; task e domanda pendente preservati"
        elif relation == TaskRelation.RELATED_FOLLOWUP.value and not provider_validated:
            plain_summary = self._contextual_follow_up_response(current_text, state, plain_summary)
        elif relation in {
            TaskRelation.ANSWER_TO_PENDING_QUESTION.value,
            TaskRelation.CONFIRMATION.value,
        }:
            next_question = ""
            missing = ()
        if (
            relation
            in {
                TaskRelation.ANSWER_TO_PENDING_QUESTION.value,
                TaskRelation.CONFIRMATION.value,
                TaskRelation.CORRECTION.value,
                TaskRelation.RELATED_FOLLOWUP.value,
            }
            and state.last_summary
            and plain_summary.casefold() == state.last_summary.casefold()
        ):
            plain_summary = self._contextual_operation_response(
                current_text,
                state,
                entities,
                plain_summary,
            )
        return CompiledIntent(
            intent=intent,
            entities=entities,
            resolved_resources={name: resource.as_dict() for name, resource in resolved.items()},
            missing_information=missing,
            capabilities_required=capabilities or self._capabilities_for(intent),
            proposed_actions=proposed_actions,
            write_required=write_required,
            confirmation_required=confirmation_required,
            success_criteria=success_criteria or self._success_criteria(intent, resolved),
            next_question=next_question,
            plain_summary=plain_summary,
            technical_summary=technical_summary,
            worker=worker,
            task_relation=relation,
            request_id=state.current_request_id,
            turn_id=state.current_turn_id,
            assistant_id=state.assistant_id,
            pending_question_id=(state.pending_question.question_id if state.pending_question and not state.pending_question.resolved else ""),
        )

    def _infer_intent(self, text: str, state: ConversationState) -> str:
        lowered = text.casefold().strip()
        if self._is_general_chat(lowered):
            return ConversationIntent.GENERAL_CHAT.value
        if self._is_web_search(lowered):
            return ConversationIntent.WEB_SEARCH.value
        if self._is_open_application(lowered):
            return ConversationIntent.OPEN_APPLICATION.value
        if state.task_relation in {
            TaskRelation.ANSWER_TO_PENDING_QUESTION.value,
            TaskRelation.INFORMATIONAL_QUESTION.value,
            TaskRelation.CONFIRMATION.value,
            TaskRelation.CORRECTION.value,
            TaskRelation.RELATED_FOLLOWUP.value,
            TaskRelation.RESUME_PREVIOUS_TASK.value,
        } and state.intent in SUPPORTED_INTENTS:
            return state.intent
        for intent, keywords in self._INTENT_KEYWORDS:
            if any(keyword in text for keyword in keywords):
                if intent is ConversationIntent.INSPECT_FILES and "confront" in text:
                    return ConversationIntent.COMPARE_DOCUMENTS.value
                if intent is ConversationIntent.INSPECT_FOLDER and any(word in text for word in ("documenti", "progetto", "repo", "repository")):
                    continue
                return intent.value
        if self._should_reuse_context(lowered, state) and state.intent in SUPPORTED_INTENTS:
            return state.intent
        return ConversationIntent.CLARIFY.value

    @staticmethod
    def _infer_entities(text: str, resolved: dict[str, ResourceResolution]) -> dict[str, Any]:
        entities: dict[str, Any] = {}
        for key, resource in resolved.items():
            if resource.selected:
                entities[key] = resource.selected
            elif resource.options:
                entities[key] = list(resource.options)
        url_match = re.search(r"https?://[^\s)>\"]+", text)
        if url_match:
            entities.setdefault("url", url_match.group(0).rstrip(".,;)"))
        else:
            domain_match = re.search(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s]*)?\b", text, re.I)
            if domain_match:
                url = domain_match.group(0).rstrip(".,;)")
                if not url.startswith(("http://", "https://")):
                    url = f"https://{url}"
                entities.setdefault("url", url)
        if "calderone" in text:
            entities.setdefault("target_name", "calderone")
        if "surf" in text:
            entities.setdefault("target_name", "surf")
        if "chrome" in text:
            entities.setdefault("application_name", "Chrome")
        elif "edge" in text:
            entities.setdefault("application_name", "Edge")
        elif "firefox" in text:
            entities.setdefault("application_name", "Firefox")
        elif "browser" in text or "internet" in text:
            entities.setdefault("application_name", "browser")
        if "desktop" in text:
            entities.setdefault("location", "desktop")
        if "documenti" in text or "documents" in text:
            entities.setdefault("location", "documents")
        name_patterns = (
            r"\b(?:cartella|progetto|workspace)\s+(?:chiamat[ao]|di nome)\s+[\"']?([\w.-]+)",
            r"\b(?:chiamala|chiamalo|nominala|nominalo|rinominala|rinominalo)\s+[\"']?([\w.-]+)",
        )
        matches = [
            match
            for pattern in name_patterns
            for match in re.finditer(pattern, text, re.I)
        ]
        if matches:
            latest = max(matches, key=lambda item: item.start())
            entities["target_name"] = latest.group(1).strip(" .,'\"")
        return entities

    @staticmethod
    def _contextual_operation_response(
        text: str,
        state: ConversationState,
        entities: dict[str, Any],
        fallback: str,
    ) -> str:
        target = str(entities.get("target_name", "")).strip()
        if target and text.startswith(("anzi", "cambia", "chiamala", "chiamalo", "nominala", "nominalo")):
            return f"Va bene, userò il nome {target} per il lavoro in corso."
        if target and any(word in text for word in ("crea", "usa", "procedi")):
            return f"Ho registrato {target} e continuo con il lavoro in corso."
        if text.strip() in {"procedi", "continua", "vai avanti", "usa quella", "usa questa"}:
            return "Continuo con il lavoro in corso usando le informazioni già raccolte."
        if state.pending_question is not None and not state.pending_question.resolved:
            return f"Ho mantenuto il lavoro in corso. {state.pending_question.original_question}"
        return fallback

    @staticmethod
    def _query_from_text(text: str) -> str:
        lowered = text.casefold()
        candidates = (
            "su wikipedia ",
            "su internet ",
            "su web ",
            "su ",
            "sul ",
            "sulla ",
            "per ",
            "di ",
        )
        for marker in candidates:
            index = lowered.find(marker)
            if index >= 0:
                candidate = text[index + len(marker):].strip(" ?!.,;:")
                if candidate:
                    return candidate
        return text.strip(" ?!.,;:")

    def _missing_information(
        self,
        intent: str,
        resolved: dict[str, ResourceResolution],
        text: str,
    ) -> tuple[str, ...]:
        missing: list[str] = []
        if intent == ConversationIntent.OPEN_APPLICATION.value:
            if not any(item.status == "RESOLVED" for item in resolved.values()):
                if not any(word in text for word in ("chrome", "browser", "edge", "firefox", "internet")):
                    missing.append("applicazione da aprire")
        if intent == ConversationIntent.WEB_SEARCH.value:
            if not any(item.status == "RESOLVED" for item in resolved.values()):
                missing.append("dominio o URL pubblico")
        if intent in {ConversationIntent.INSPECT_FOLDER.value, ConversationIntent.INSPECT_FILES.value, ConversationIntent.CREATE_DOCUMENT.value, ConversationIntent.ORGANIZE_FILES.value, ConversationIntent.ANALYZE_ARCHIVE.value, ConversationIntent.INSPECT_PROJECT.value}:
            if not any(item.status == "RESOLVED" for item in resolved.values()):
                if any(word in text for word in ("desktop", "documenti", "documents", "workspace")):
                    missing.append("nome o percorso della cartella")
                else:
                    missing.append("cartella o percorso di riferimento")
        if intent == ConversationIntent.COMPARE_DOCUMENTS.value:
            if not any("file" in key or "folder" in key for key in resolved):
                missing.append("documenti da confrontare")
            if "progetto" in text and "project" not in text:
                missing.append("documento o progetto di riferimento")
            if any(self._unsupported_file(resource) for resource in resolved.values()):
                missing.append("formato non supportato")
        if intent == ConversationIntent.INSPECT_FILES.value and any(self._unsupported_file(resource) for resource in resolved.values()):
            missing.append("formato non supportato")
        if intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value} and not any(item.status == "RESOLVED" for item in resolved.values()):
            missing.append("dominio o URL pubblico")
        if intent in {ConversationIntent.CREATE_AGENT.value, ConversationIntent.DEVELOPER_TASK.value} and not resolved:
            missing.append("progetto o workspace di lavoro")
        return tuple(dict.fromkeys(missing))

    def _question_for(
        self,
        intent: str,
        resolved: dict[str, ResourceResolution],
        missing: Sequence[str],
        text: str,
        entities: dict[str, Any] | None = None,
    ) -> str:
        entities = entities or {}
        if any(item.status == "AMBIGUOUS" for item in resolved.values()):
            options = next((item.options for item in resolved.values() if item.status == "AMBIGUOUS"), ())
            if options:
                options_text = "; ".join(options[:4])
                return f"Ho trovato più corrispondenze. Quale vuoi usare? {options_text}"
            return "Ho trovato più corrispondenze. Quale vuoi usare?"
        if any(item.status == "MISSING" for item in resolved.values()) or missing:
            if intent == ConversationIntent.OPEN_APPLICATION.value:
                target = str(entities.get("application_name", "")).strip() or str(entities.get("target_name", "")).strip() or "il browser"
                return f"Certo, Apro {target}. Ti mostrerò l'operazione mentre la eseguo."
            if intent == ConversationIntent.WEB_SEARCH.value:
                query = str(entities.get("query", "")).strip() or str(entities.get("target_name", "")).strip()
                if query:
                    return f"Va bene ?? Cerco informazioni aggiornate su {query} e confronto le fonti principali."
                return "Va bene ?? Cerco informazioni aggiornate online e ti mostro le fonti principali."
            if intent == ConversationIntent.GENERAL_CHAT.value:
                return "Certo, Sono qui per aiutarti. Dimmi pure cosa vuoi fare."
            if intent in {
                ConversationIntent.CREATE_DOCUMENT.value,
                ConversationIntent.ORGANIZE_FILES.value,
                ConversationIntent.CREATE_AGENT.value,
                ConversationIntent.DEVELOPER_TASK.value,
            }:
                return "La risorsa non esiste. Vuoi che la crei o che ne selezioni un'altra?"
            if any(self._unsupported_file(resource) for resource in resolved.values()):
                return "Il worker disponibile non legge questo formato. Vuoi usare un file supportato o un altro worker?"
            if intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value}:
                return "Quale sito o dominio pubblico devo usare?"
            if intent in {ConversationIntent.COMPARE_DOCUMENTS.value, ConversationIntent.INSPECT_FILES.value}:
                return "Quali documenti devo usare come riferimento?"
            if any(word in text for word in ("desktop", "documenti", "documents", "workspace")) or "cartella" in text:
                target = str(entities.get("target_name", "")).strip() or "la cartella richiesta"
                location = self._location_phrase(entities)
                return f"Posso cercare automaticamente la cartella {target}{location} oppure puoi selezionarla."
            return "Posso cercare automaticamente la cartella richiesta oppure puoi selezionarla."
        if any(item.requires_confirmation for item in resolved.values()):
            return "Questo percorso richiede conferma esplicita. Vuoi procedere?"
        return ""

    def _capabilities_for(self, intent: str) -> tuple[str, ...]:
        if intent in self._WORKER_MAP:
            return tuple(item for item in self._WORKER_MAP[intent][1:] if item)
        return ()

    def _worker_for(self, intent: str) -> str:
        return self._WORKER_MAP.get(intent, ("local_filesystem",))[0]

    def _proposed_actions(
        self,
        intent: str,
        resolved: dict[str, ResourceResolution],
        entities: dict[str, Any],
        confirmation_required: bool,
    ) -> tuple[dict[str, Any], ...]:
        actions: list[dict[str, Any]] = []
        if intent == ConversationIntent.OPEN_APPLICATION.value:
            target = str(entities.get("application_name", "")).strip() or str(entities.get("target_name", "")).strip() or "browser"
            actions.append({"worker": "browser_reader", "action": "open_public_url", "url": "about:blank", "application": target})
            return tuple(actions)
        if intent == ConversationIntent.WEB_SEARCH.value:
            target = str(entities.get("url", "")).strip() or str(entities.get("query", "")).strip()
            if target:
                actions.append({"worker": "browser_reader", "action": "search_web", "query": target})
            return tuple(actions)
        if intent == ConversationIntent.GENERAL_CHAT.value:
            return tuple()
        if intent == ConversationIntent.INSPECT_FOLDER.value:
            for resource in resolved.values():
                if resource.kind in {"folder", "workspace"} and resource.selected:
                    actions.append({"worker": "local_filesystem", "action": "list_directory", "path": resource.selected, "recursive": True})
                    break
        elif intent == ConversationIntent.INSPECT_FILES.value:
            for resource in resolved.values():
                if resource.selected:
                    actions.append({"worker": "local_filesystem", "action": "list_directory", "path": str(Path(resource.selected).parent)})
                    if Path(resource.selected).is_file():
                        actions.append({"worker": "local_filesystem", "action": "read_text_file", "path": resource.selected})
                    break
        elif intent == ConversationIntent.COMPARE_DOCUMENTS.value:
            selected = [item.selected for item in resolved.values() if item.selected][:2]
            actions.extend({"worker": "documents_worker", "action": "read_text_file", "path": item} for item in selected)
            if len(selected) >= 2:
                actions.append({"worker": "documents_worker", "action": "compare_documents", "left": selected[0], "right": selected[1]})
        elif intent == ConversationIntent.CREATE_DOCUMENT.value:
            actions.append({"worker": "documents_worker", "action": "create_document", "path": entities.get("target_path", ""), "requires_confirmation": confirmation_required})
        elif intent == ConversationIntent.ORGANIZE_FILES.value:
            for resource in resolved.values():
                if resource.selected:
                    actions.append({"worker": "local_filesystem", "action": "inspect", "path": resource.selected})
                    break
        elif intent == ConversationIntent.ANALYZE_ARCHIVE.value:
            for resource in resolved.values():
                if resource.selected:
                    actions.append({"worker": "local_filesystem", "action": "list_directory", "path": resource.selected})
                    break
        elif intent == ConversationIntent.INSPECT_PROJECT.value:
            actions.append({"worker": "coding_agent_runtime", "action": "repo_map"})
            actions.append({"worker": "coding_agent_runtime", "action": "git_diff"})
        elif intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            target = next((item.selected for item in resolved.values() if item.selected), entities.get("url", ""))
            if target:
                actions.append({"worker": "browser_reader", "action": "open_public_url", "url": target})
        elif intent == ConversationIntent.CREATE_AGENT.value:
            actions.append({"worker": "agent_builder", "action": "analyze"})
        elif intent == ConversationIntent.DEVELOPER_TASK.value:
            actions.append({"worker": "coding_agent_runtime", "action": "run"})
        return tuple(actions)

    def _success_criteria(self, intent: str, resolved: dict[str, ResourceResolution]) -> tuple[str, ...]:
        if intent == ConversationIntent.OPEN_APPLICATION.value:
            return ("applicazione individuata", "finestra aperta", "risposta cordiale pronta")
        if intent == ConversationIntent.WEB_SEARCH.value:
            return ("ricerca avviata", "fonti pubbliche consultate", "risultato verificato")
        if intent == ConversationIntent.GENERAL_CHAT.value:
            return ("risposta cordiale", "nessuna azione esterna richiesta", "contesto non contaminato")
        if intent == ConversationIntent.INSPECT_FOLDER.value:
            return ("cartella risolta", "contenuto elencato in modo ricorsivo", "rapporto preparato")
        if intent == ConversationIntent.INSPECT_FILES.value:
            return ("file risolti", "contenuto letto o segnalato", "rapporto preparato")
        if intent == ConversationIntent.COMPARE_DOCUMENTS.value:
            return ("documenti risolti", "differenze spiegate", "confronto preparato")
        if intent == ConversationIntent.CREATE_DOCUMENT.value:
            return ("destinazione risolta", "documento creato", "verifica completata")
        if intent == ConversationIntent.ORGANIZE_FILES.value:
            return ("file identificati", "piano di riordino pronto", "approvazione richiesta se necessario")
        if intent == ConversationIntent.ANALYZE_ARCHIVE.value:
            return ("archivio individuato", "contenuto catalogato", "riepilogo preparato")
        if intent == ConversationIntent.INSPECT_PROJECT.value:
            return ("progetto risolto", "repo map disponibile", "test o diff valutati")
        if intent == ConversationIntent.BROWSER_TASK.value:
            return ("dominio verificato", "pagina letta con fonti locali", "risultato referenziato")
        if intent == ConversationIntent.CREATE_AGENT.value:
            return ("manifesto agente preparato", "permessi chiari", "approvazione richiesta")
        if intent == ConversationIntent.DEVELOPER_TASK.value:
            return ("workspace risolto", "piano di sviluppo pronto", "test previsti")
        return ("richiesta compresa", "piano validato", "esecuzione osservabile")

    def _plain_summary(
        self,
        intent: str,
        resolved: dict[str, ResourceResolution],
        entities: dict[str, Any],
        write_required: bool,
        confirmation_required: bool,
    ) -> str:
        if intent == ConversationIntent.GENERAL_CHAT.value:
            return self._general_chat_response("")
        if intent == ConversationIntent.OPEN_APPLICATION.value:
            target = str(entities.get("application_name", "")).strip() or str(entities.get("target_name", "")).strip() or "il browser"
            return f"Certo, apro {target}. Ti mostrerò l'operazione mentre la eseguo."
        if intent == ConversationIntent.WEB_SEARCH.value:
            query = str(entities.get("query", "")).strip() or str(entities.get("target_name", "")).strip()
            if query:
                return f"Va bene, cerco informazioni aggiornate su {query} e confronto le fonti principali."
            return "Va bene, cerco informazioni aggiornate online e ti mostro le fonti principali."
        if intent == ConversationIntent.INSPECT_FOLDER.value:
            selected = next(
                (
                    Path(resource.selected).resolve()
                    for resource in resolved.values()
                    if resource.selected and resource.kind in {"folder", "workspace"}
                ),
                None,
            )
            target = str(entities.get("target_name", "")).strip()
            location = self._location_phrase(entities)
            if selected is not None:
                return "\n".join(
                    (
                        f"Ho trovato la cartella:\n{selected}",
                        "",
                        "Controllerò:",
                        "- sottocartelle;",
                        "- file presenti;",
                        "- tipi e dimensioni;",
                        "- file illeggibili o anomali.",
                        "",
                        "Non modificherò nulla.",
                    )
                )
            if any(item.status in {"AMBIGUOUS", "MISSING"} for item in resolved.values()):
                label = target or "la cartella richiesta"
                return f"Posso cercare automaticamente la cartella {label}{location} oppure puoi selezionarla."
        resource_lines: list[str] = []
        for label, resource in resolved.items():
            if resource.selected:
                resource_lines.append(f"- {label}: {resource.selected}")
            elif resource.options:
                resource_lines.append(f"- {label}: {', '.join(resource.options)}")
        if not resource_lines:
            resource_lines.append("- nessuna risorsa ancora risolta")
        action_text = {
            ConversationIntent.INSPECT_FOLDER.value: "controllerò cartelle e file nella posizione trovata",
            ConversationIntent.INSPECT_FILES.value: "leggerò i file supportati e segnalerò eventuali problemi",
            ConversationIntent.COMPARE_DOCUMENTS.value: "confronterò i documenti indicati e preparerò un confronto leggibile",
            ConversationIntent.CREATE_DOCUMENT.value: "creerò il documento richiesto nella cartella autorizzata",
            ConversationIntent.ORGANIZE_FILES.value: "preparerò un piano per ordinare o spostare i file richiesti",
            ConversationIntent.ANALYZE_ARCHIVE.value: "analizzerò l'archivio e ne riassumerò il contenuto",
            ConversationIntent.INSPECT_PROJECT.value: "raccoglierò repo map, test e diff per il progetto",
            ConversationIntent.BROWSER_TASK.value: "userò solo fonti pubbliche consentite per la pagina richiesta",
            ConversationIntent.OPEN_APPLICATION.value: "aprirò l'applicazione richiesta senza cercare file inutili",
            ConversationIntent.WEB_SEARCH.value: "cercherò online usando fonti pubbliche consentite",
            ConversationIntent.CREATE_AGENT.value: "preparerò la struttura dell'assistente da creare",
            ConversationIntent.DEVELOPER_TASK.value: "preparerò un piano di sviluppo controllato per il repository",
        }.get(intent, "preparerò un piano controllato")
        safety = "Nessuna modifica senza approvazione." if write_required or confirmation_required else "Nessuna modifica prevista."
        title = {
            ConversationIntent.INSPECT_FOLDER.value: f"Controllo cartella {self._friendly_name(entities)}",
            ConversationIntent.INSPECT_FILES.value: "Controllo file richiesti",
            ConversationIntent.COMPARE_DOCUMENTS.value: "Confronto documenti",
            ConversationIntent.CREATE_DOCUMENT.value: "Creazione documento",
            ConversationIntent.ORGANIZE_FILES.value: "Riordino file",
            ConversationIntent.ANALYZE_ARCHIVE.value: "Analisi archivio",
            ConversationIntent.INSPECT_PROJECT.value: "Controllo progetto",
            ConversationIntent.BROWSER_TASK.value: "Controllo pagina web",
            ConversationIntent.OPEN_APPLICATION.value: "Apertura applicazione",
            ConversationIntent.WEB_SEARCH.value: "Ricerca web",
            ConversationIntent.OPEN_APPLICATION.value: "Apertura applicazione",
            ConversationIntent.WEB_SEARCH.value: "Ricerca web",
            ConversationIntent.CREATE_AGENT.value: "Creazione assistente",
            ConversationIntent.DEVELOPER_TASK.value: "Attività sviluppatore",
        }.get(intent, "Lavoro guidato LCO AI")
        return "\n".join(
            (
                f"Ho capito che vuoi:\n{title}.",
                "Cartelle e risorse:",
                *resource_lines,
                "Cosa farò:",
                f"- {action_text}",
                f"- {safety}",
            )
        )

    def _technical_summary(
        self,
        intent: str,
        resolved: dict[str, ResourceResolution],
        missing: Sequence[str],
        worker: str,
    ) -> str:
        resources = ", ".join(
            f"{key}={item.selected or '/'.join(item.options) or item.query}" for key, item in resolved.items()
        ) or "nessuna"
        missing_text = ", ".join(missing) or "nessuna"
        return f"intent={intent}; worker={worker}; risorse={resources}; informazioni mancanti={missing_text}"
    @staticmethod
    def _single_question(question: object) -> str | None:
        if question is None:
            return None
        text = str(question).strip()
        if text.casefold() in {"none", "null", "n/a", "na", "nessuna", "nessuno"}:
            return None
        return text or None

    @staticmethod
    def _friendly_name(entities: dict[str, Any]) -> str:
        for key in ("target_name", "name", "project_name"):
            value = str(entities.get(key, "")).strip()
            if value:
                return value[:1].upper() + value[1:]
        return "il lavoro"

    @staticmethod
    def _location_phrase(entities: dict[str, Any]) -> str:
        location = str(entities.get("location", "")).strip().casefold()
        if location == "desktop":
            return " sul Desktop"
        if location in {"documents", "documenti"}:
            return " nei Documenti"
        if location in {"downloads", "scaricamenti"}:
            return " nei Download"
        if location == "workspace":
            return " nel workspace"
        return ""

    def _unsupported_file(self, resource: ResourceResolution) -> bool:
        if resource.status != "RESOLVED" or not resource.selected:
            return False
        path = Path(resource.selected)
        return path.is_file() and path.suffix.casefold() not in self._SUPPORTED_TEXT_SUFFIXES


class ConversationalOrchestrator:
    """Persistent chat-to-intent orchestration."""

    def __init__(
        self,
        workspace: Path,
        *,
        state_dir: Path | None = None,
        provider: Any | None = None,
        resolver: ResourceResolver | None = None,
    ) -> None:
        self.workspace = workspace.expanduser().resolve()
        self.state_dir = (state_dir or Path(".lco-state") / "conversation").resolve()
        self.store = ConversationStore(self.state_dir)
        self.resolver = resolver or ResourceResolver(self.workspace)
        self.compiler = IntentCompiler(provider)
        self.relation_resolver = TaskRelationResolver()

    def state(self) -> ConversationState:
        state = self.store.load()
        if state is None:
            state = ConversationState(conversation_id=uuid4().hex)
        return state

    def preview(self, message: str, *, attachments: Sequence[str] = ()) -> ConversationDraft:
        """Build a draft without mutating the persistent state or consulting the provider."""
        clean = message.strip()
        if not clean:
            raise ValueError("message must not be empty")
        state = self.state()
        self._prepare_turn(state, clean)
        compiled = IntentCompiler(None).compile(
            state=state,
            message=clean,
            resolver=self.resolver,
            attachments=attachments,
        )
        return self._draft_from_state(state, compiled)

    def reset(self) -> ConversationState:
        state = ConversationState(conversation_id=uuid4().hex)
        self.store.save(state)
        return state

    def ingest(self, message: str, *, attachments: Sequence[str] = ()) -> ConversationDraft:
        clean = message.strip()
        if not clean:
            raise ValueError("message must not be empty")
        state = self.state()
        turn = self._prepare_turn(state, clean)
        if turn.task_relation is TaskRelation.NEW_TASK:
            self._reset_task_scope(state, clean)
            state.current_request_id = turn.request_id
            state.current_turn_id = turn.turn_id
            state.task_relation = turn.task_relation.value
            state.active_task_id = uuid4().hex
        elif turn.task_relation is TaskRelation.CANCEL_CURRENT_TASK:
            state.execution_state = "CANCELLED"
        self._apply_pending_question_relation(state, clean, turn.task_relation)
        compiled = self.compiler.compile(
            state=state,
            message=clean,
            resolver=self.resolver,
            attachments=attachments,
        )
        state.messages.append(
            ConversationMessage(
                "user",
                clean,
                request_id=state.current_request_id,
                turn_id=state.current_turn_id,
            )
        )
        self._merge_state(state, compiled, clean)
        self.store.save(state)
        return self._draft_from_state(state, compiled)

    def _prepare_turn(self, state: ConversationState, message: str) -> TurnContext:
        relation = self.relation_resolver.resolve(
            message,
            active_task_id=state.active_task_id,
            pending_question=state.pending_question,
            active_resource=state.active_resource_path,
            previous_answer=state.last_summary,
        )
        turn = TurnContext(
            conversation_id=state.conversation_id,
            turn_id=uuid4().hex,
            request_id=uuid4().hex,
            assistant_id=state.assistant_id,
            timestamp=datetime.now(UTC).isoformat(),
            original_text=message,
            task_relation=relation,
            active_task_id=state.active_task_id,
            pending_question_id=(state.pending_question.question_id if state.pending_question else ""),
            active_resource=state.active_resource_path,
        )
        state.current_request_id = turn.request_id
        state.current_turn_id = turn.turn_id
        state.task_relation = relation.value
        if not state.active_task_id and relation not in {
            TaskRelation.GENERAL_CHAT,
            TaskRelation.INFORMATIONAL_QUESTION,
            TaskRelation.RELATED_FOLLOWUP,
        }:
            state.active_task_id = uuid4().hex
        return turn

    @staticmethod
    def _apply_pending_question_relation(
        state: ConversationState,
        message: str,
        relation: TaskRelation,
    ) -> None:
        pending = state.pending_question
        if pending is None or pending.resolved:
            return
        if relation is TaskRelation.INFORMATIONAL_QUESTION:
            pending.suspended_by_information_question = True
            return
        if relation in {TaskRelation.ANSWER_TO_PENDING_QUESTION, TaskRelation.CONFIRMATION}:
            pending.resolved = True
            pending.resolved_value = message.strip()
            pending.suspended_by_information_question = False
            state.expected_answer = ""
            state.asked_questions.clear()
            if pending.missing_field:
                state.acquired_information[pending.missing_field] = message.strip()

    @staticmethod
    def _reset_task_scope(state: ConversationState, objective: str) -> None:
        """Clear transient task data while preserving conversation history."""
        state.original_objective = objective
        state.acquired_information.clear()
        state.missing_information.clear()
        state.resources.clear()
        state.active_resource_type = ""
        state.active_resource_path = ""
        state.active_resource_name = ""
        state.active_listing.clear()
        state.active_task = ""
        state.last_result = ""
        state.performed_operations.clear()
        state.allowed_follow_ups.clear()
        state.intent = ""
        state.requested_operations.clear()
        state.required_permissions.clear()
        state.asked_questions.clear()
        state.expected_answer = ""
        state.current_plan = None
        state.execution_state = "IDLE"
        state.last_summary = ""
        state.last_technical_summary = ""
        state.pending_question = None
        state.provider_telemetry.clear()

    def _merge_state(self, state: ConversationState, compiled: CompiledIntent, message: str) -> None:
        state.messages = state.messages[-20:]
        state.task_relation = compiled.task_relation
        if not (
            compiled.task_relation == TaskRelation.INFORMATIONAL_QUESTION.value
            and state.intent
        ):
            state.intent = compiled.intent
        state.last_summary = compiled.plain_summary
        state.last_technical_summary = compiled.technical_summary
        state.updated_at = datetime.now(UTC).isoformat()
        state.missing_information = list(compiled.missing_information)
        state.requested_operations = list(compiled.capabilities_required)
        state.required_permissions = self._required_permissions(compiled)
        state.execution_state = self._status_for(compiled)
        state.acquired_information["last_message"] = message
        telemetry = getattr(self.compiler.provider, "last_telemetry", None)
        if telemetry is not None and hasattr(telemetry, "as_dict"):
            state.provider_telemetry = telemetry.as_dict()
        for key in ("target_name", "location", "url"):
            value = compiled.entities.get(key)
            if isinstance(value, str) and value.strip():
                state.acquired_information[key] = value.strip()
        active_resource = self._active_resource_from_compiled(compiled)
        if active_resource is not None:
            state.active_resource_type = active_resource.kind
            state.active_resource_path = active_resource.selected
            state.active_resource_name = active_resource.query or Path(active_resource.selected).name
            state.allowed_follow_ups = list(self._allowed_follow_ups_for(active_resource.kind))
            state.active_task = str(compiled.entities.get("follow_up_intent", compiled.intent)).strip() or compiled.intent
            state.acquired_information["active_resource_type"] = state.active_resource_type
            state.acquired_information["active_resource_path"] = state.active_resource_path
            state.acquired_information["active_resource_name"] = state.active_resource_name
            state.acquired_information["active_task"] = state.active_task
            state.acquired_information["allowed_follow_ups"] = ", ".join(state.allowed_follow_ups)
        elif compiled.intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            browser_target = str(compiled.entities.get("url", "")).strip()
            if not browser_target:
                browser_target = str(compiled.entities.get("query", "")).strip()
            if not browser_target:
                browser_target = str(compiled.entities.get("target_name", "")).strip()
            if not browser_target:
                browser_target = compiled.plain_summary.strip()
            if browser_target:
                state.active_resource_type = "page"
                state.active_resource_path = browser_target
                state.active_resource_name = browser_target
                state.allowed_follow_ups = list(self._allowed_follow_ups_for(state.active_resource_type))
                state.active_task = compiled.intent
                state.acquired_information["active_resource_type"] = state.active_resource_type
                state.acquired_information["active_resource_path"] = state.active_resource_path
                state.acquired_information["active_resource_name"] = state.active_resource_name
                state.acquired_information["active_task"] = state.active_task
                state.acquired_information["allowed_follow_ups"] = ", ".join(state.allowed_follow_ups)
        if compiled.proposed_actions:
            state.performed_operations = [
                str(action.get("action") or action.get("worker") or "").strip()
                for action in compiled.proposed_actions
                if isinstance(action, dict) and str(action.get("action") or action.get("worker") or "").strip()
            ]
        if compiled.next_question:
            state.asked_questions.append(compiled.next_question)
            state.expected_answer = compiled.next_question
            current_pending = state.pending_question
            if current_pending is None or current_pending.resolved or current_pending.original_question != compiled.next_question:
                state.pending_question = PendingQuestion.create(
                    conversation_id=state.conversation_id,
                    related_task_id=state.active_task_id,
                    question=compiled.next_question,
                    missing_field=compiled.missing_information[0] if compiled.missing_information else "",
                    referenced_object=state.active_resource_name,
                )
        if compiled.resolved_resources:
            state.resources = {
                key: [item] if isinstance(item, dict) else [{"value": item}]
                for key, item in compiled.resolved_resources.items()
            }
        state.current_plan = compiled.as_dict()

    def record_result(self, payload: Any, *, task_request: ConversationTaskRequest | None = None) -> ConversationState:
        state = self.state()
        summary = ""
        operations: list[str] = []
        active_listing: list[dict[str, object]] = []
        active_resource_type = state.active_resource_type.strip()
        active_resource_path = state.active_resource_path.strip()
        active_resource_name = state.active_resource_name.strip()
        if task_request is not None:
            summary = task_request.summary.strip()
            if isinstance(task_request.metadata, dict):
                action_intent = task_request.metadata.get("action_intent", {})
                if isinstance(action_intent, dict):
                    for key in ("intent", "follow_up_intent", "action"):
                        value = action_intent.get(key)
                        if isinstance(value, str) and value.strip():
                            operations.append(value.strip())
                capability_request = task_request.metadata.get("capability_request", {})
                if isinstance(capability_request, dict):
                    value = capability_request.get("intent")
                    if isinstance(value, str) and value.strip():
                        operations.append(value.strip())
                    selected_path = ""
                    for key in ("path", "selected", "target_path"):
                        maybe = capability_request.get(key)
                        if isinstance(maybe, str) and maybe.strip():
                            selected_path = maybe.strip()
                            break
                    if not selected_path:
                        paths = capability_request.get("paths", [])
                        if isinstance(paths, list):
                            selected_path = next((str(item).strip() for item in paths if isinstance(item, str) and item.strip()), "")
                    if selected_path:
                        active_resource_path = selected_path
                        active_resource_name = Path(selected_path).name or active_resource_name
                        if value == "LIST_DIRECTORY":
                            active_resource_type = "folder"
                    if not active_resource_type:
                        if value == "LIST_DIRECTORY":
                            active_resource_type = "folder"
                        elif value in {"READ_TEXT", "OPEN_FILE"}:
                            active_resource_type = "file"
                action_intent_payload = task_request.metadata.get("action_intent", {})
                if isinstance(action_intent_payload, dict):
                    resolved_resources = action_intent_payload.get("resolved_resources", {})
                    if isinstance(resolved_resources, dict):
                        for resource in resolved_resources.values():
                            if not isinstance(resource, dict):
                                continue
                            selected = str(resource.get("selected", "")).strip()
                            if not selected:
                                continue
                            active_resource_path = selected
                            active_resource_name = str(resource.get("query", "")).strip() or Path(selected).name
                            kind = str(resource.get("kind", "")).strip()
                            if kind:
                                active_resource_type = kind
                            break
        if isinstance(payload, dict):
            summary = str(payload.get("summary", summary) or summary).strip()
            result = payload.get("result", {})
            if isinstance(result, dict):
                summary = str(result.get("summary", result.get("result", summary)) or summary).strip()
                output = result.get("output", {})
                if isinstance(output, dict):
                    maybe_items = output.get("items", [])
                    if isinstance(maybe_items, list):
                        active_listing = self._normalize_listing(maybe_items)
                    for key in ("requested_action", "executor", "capability_id"):
                        value = output.get(key)
                        if isinstance(value, str) and value.strip():
                            operations.append(value.strip())
                            break
        if summary:
            state.last_result = summary
        if active_resource_type:
            state.active_resource_type = active_resource_type
        if active_resource_path:
            state.active_resource_path = active_resource_path
        if active_resource_name:
            state.active_resource_name = active_resource_name
        if operations:
            state.performed_operations = list(dict.fromkeys((*state.performed_operations, *operations)))
        if active_listing:
            state.active_listing = active_listing
        state.allowed_follow_ups = list(dict.fromkeys((*state.allowed_follow_ups, *self._allowed_follow_ups_for(state.active_resource_type))))
        if state.active_resource_type:
            state.acquired_information["active_resource_type"] = state.active_resource_type
        if state.active_resource_path:
            state.acquired_information["active_resource_path"] = state.active_resource_path
        if state.active_resource_name:
            state.acquired_information["active_resource_name"] = state.active_resource_name
        if state.active_task:
            state.acquired_information["active_task"] = state.active_task
        if state.allowed_follow_ups:
            state.acquired_information["allowed_follow_ups"] = ", ".join(state.allowed_follow_ups)
        state.updated_at = datetime.now(UTC).isoformat()
        self.store.save(state)
        return state

    @staticmethod
    def _required_permissions(compiled: CompiledIntent) -> list[str]:
        permissions: list[str] = []
        if compiled.write_required:
            permissions.append("write")
        if compiled.confirmation_required:
            permissions.append("confirmation")
        if compiled.intent == ConversationIntent.BROWSER_TASK.value:
            permissions.append("network_public")
        if compiled.intent == ConversationIntent.DEVELOPER_TASK.value:
            permissions.extend(["workspace", "tests", "diff"])
        return permissions

    @staticmethod
    def _status_for(compiled: CompiledIntent) -> str:
        if compiled.next_question:
            return ConversationStatus.ASK_IF_NEEDED.value
        if compiled.confirmation_required:
            return ConversationStatus.APPROVE_IF_NEEDED.value
        if compiled.intent in {ConversationIntent.INSPECT_FOLDER.value, ConversationIntent.INSPECT_FILES.value, ConversationIntent.COMPARE_DOCUMENTS.value, ConversationIntent.ANALYZE_ARCHIVE.value, ConversationIntent.INSPECT_PROJECT.value, ConversationIntent.BROWSER_TASK.value}:
            return ConversationStatus.ACT.value
        return ConversationStatus.PLAN.value

    def _draft_from_state(self, state: ConversationState, compiled: CompiledIntent) -> ConversationDraft:
        assistant_manifest = self._assistant_manifest(state, compiled)
        task_request = self._task_request(state, compiled)
        acquired_information = dict(state.acquired_information)
        for key in ("target_name", "location", "url", "active_resource_type", "active_resource_path", "active_resource_name"):
            value = compiled.entities.get(key)
            if isinstance(value, str) and value.strip():
                acquired_information[key] = value.strip()
        follow_up_intent = str(compiled.entities.get("follow_up_intent", "")).strip()
        if follow_up_intent:
            acquired_information["active_task"] = follow_up_intent
        elif state.active_task:
            acquired_information["active_task"] = state.active_task
        if state.allowed_follow_ups:
            acquired_information["allowed_follow_ups"] = ", ".join(state.allowed_follow_ups)
        return ConversationDraft(
            conversation_id=state.conversation_id,
            state=self._coerce_status(self._status_for(compiled)),
            intent=compiled.intent,
            title=self._title_for(compiled),
            name=self._name_for(state, compiled),
            purpose=state.original_objective or compiled.plain_summary,
            folders=tuple(self._folder_values(compiled)),
            domains=tuple(self._domain_values(compiled)),
            mode=self._mode_for(compiled),
            max_steps=self._max_steps_for(compiled),
            actions=tuple(self._actions_for(compiled)),
            confirmations=tuple(self._confirmations_for(compiled)),
            stop_condition=self._stop_condition_for(compiled),
            question=compiled.next_question or "",
            summary=compiled.plain_summary,
            technical_summary=compiled.technical_summary,
            resolved_resources=compiled.resolved_resources,
            missing_information=compiled.missing_information,
            capabilities_required=compiled.capabilities_required,
            proposed_actions=compiled.proposed_actions,
            write_required=compiled.write_required,
            confirmation_required=compiled.confirmation_required,
            success_criteria=compiled.success_criteria,
            task_request=task_request,
            assistant_manifest=assistant_manifest,
            original_objective=state.original_objective,
            messages=tuple(state.messages),
            acquired_information=acquired_information,
            execution_state=state.execution_state,
            plain_response=compiled.plain_summary,
            technical_response=compiled.technical_summary,
            request_id=compiled.request_id,
            turn_id=compiled.turn_id,
            assistant_id=compiled.assistant_id,
            task_relation=compiled.task_relation,
            pending_question_id=(state.pending_question.question_id if state.pending_question and not state.pending_question.resolved else ""),
        )

    def _assistant_manifest(self, state: ConversationState, compiled: CompiledIntent) -> dict[str, object] | None:
        if compiled.intent not in {ConversationIntent.CREATE_AGENT.value, ConversationIntent.DEVELOPER_TASK.value}:
            return None
        folders = self._folder_values(compiled)
        domains = self._domain_values(compiled)
        steps = []
        for index, action in enumerate(compiled.proposed_actions[:5], 1):
            step_action = str(action.get("action") or action.get("worker") or "show_status")
            steps.append(
                {
                    "step_id": f"step-{index}",
                    "action": step_action if step_action not in {"compare_documents"} else "show_status",
                    "parameters": {k: str(v) for k, v in action.items() if k in {"path", "url", "left", "right"}},
                    "requires_confirmation": bool(compiled.confirmation_required or action.get("requires_confirmation", False)),
                }
            )
        if not steps:
            steps.append(
                {
                    "step_id": "step-1",
                    "action": "show_status",
                    "parameters": {},
                    "requires_confirmation": False,
                }
            )
        return {
            "agent_id": self._slug(compiled.intent, state.original_objective),
            "name": self._name_for(state, compiled),
            "version": "1.0.0",
            "objective": state.original_objective or compiled.plain_summary,
            "mode": self._mode_for(compiled),
            "system_prompt": "LCO AI operates under human approval, bounded capabilities and audit.",
            "steps": steps,
            "capabilities": list(compiled.capabilities_required),
            "filesystem_paths": folders,
            "allowed_domains": domains,
            "dependencies": list(compiled.capabilities_required),
            "confirmations": list(self._confirmations_for(compiled)),
            "credentials": [],
            "timeout_seconds": 30.0,
            "retry_limit": 0,
            "stop_condition": self._stop_condition_for(compiled),
            "success_condition": " ".join(compiled.success_criteria),
            "failure_condition": "A required step remains unverified.",
            "audit": True,
            "rollback": True,
        }

    def _task_request(self, state: ConversationState, compiled: CompiledIntent) -> ConversationTaskRequest | None:
        if compiled.intent in {ConversationIntent.CREATE_AGENT.value, ConversationIntent.DEVELOPER_TASK.value}:
            return None
        if compiled.next_question and not compiled.confirmation_required:
            return None
        metadata: dict[str, object] = {
            "conversation_id": state.conversation_id,
            "intent": compiled.intent,
            "action_intent": self._action_intent(compiled),
            "conversation_state": compiled.as_dict(),
            "capability_confirmation": compiled.confirmation_required,
            "execution_mode": "local_only" if compiled.intent not in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value} else "orchestrated",
            "interpretation_provider": "lco_ai",
            "cloud_used": False,
            "local_intelligence_profile": select_operational_profile(
                state.original_objective or compiled.plain_summary
            ).value,
            "continue_until_result": select_operational_profile(
                state.original_objective or compiled.plain_summary
            ).value
            == "MAXIMUM_QUALITY",
        }
        if compiled.intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            metadata["handler"] = "openclaw_capability_router"
            metadata["capability_request"] = self._browser_capability_request(compiled)
            return ConversationTaskRequest(
                title=state.original_objective or compiled.plain_summary,
                handler="openclaw_capability_router",
                metadata=metadata,
                summary=compiled.plain_summary,
                requires_confirmation=compiled.confirmation_required,
            )
        if compiled.intent in {ConversationIntent.INSPECT_FOLDER.value, ConversationIntent.INSPECT_FILES.value, ConversationIntent.COMPARE_DOCUMENTS.value, ConversationIntent.ORGANIZE_FILES.value, ConversationIntent.ANALYZE_ARCHIVE.value}:
            metadata["handler"] = "openclaw_capability_router"
            metadata["capability_request"] = self._filesystem_capability_request(compiled)
            return ConversationTaskRequest(
                title=state.original_objective or compiled.plain_summary,
                handler="openclaw_capability_router",
                metadata=metadata,
                summary=compiled.plain_summary,
                requires_confirmation=compiled.confirmation_required,
            )
        if compiled.intent == ConversationIntent.INSPECT_PROJECT.value:
            metadata["handler"] = "coding_agent_runtime"
            metadata["task_kind"] = "inspect_project"
            return ConversationTaskRequest(
                title=state.original_objective or compiled.plain_summary,
                handler="coding_agent_runtime",
                metadata=metadata,
                summary=compiled.plain_summary,
                requires_confirmation=compiled.confirmation_required,
            )
        return None

    @staticmethod
    def _action_intent(compiled: CompiledIntent) -> dict[str, object]:
        payload = {
            "intent": compiled.intent,
            "resolved_resources": compiled.resolved_resources,
            "missing_information": list(compiled.missing_information),
            "capabilities_required": list(compiled.capabilities_required),
            "proposed_actions": list(compiled.proposed_actions),
            "write_required": compiled.write_required,
            "confirmation_required": compiled.confirmation_required,
            "success_criteria": list(compiled.success_criteria),
            "next_question": compiled.next_question,
        }
        return payload

    @staticmethod
    def _allowed_follow_ups_for(resource_type: str) -> tuple[str, ...]:
        lowered = resource_type.casefold().strip()
        if lowered in {"folder", "workspace"}:
            return (
                "describe_files",
                "inspect_file_contents",
                "summarize_files",
                "find_duplicates",
                "find_errors",
                "generate_report",
                "continue_previous_task",
            )
        if lowered == "file":
            return (
                "inspect_file_contents",
                "summarize_files",
                "find_errors",
                "generate_report",
                "continue_previous_task",
            )
        return ("continue_previous_task",)

    @staticmethod
    def _normalize_listing(items: Sequence[object]) -> list[dict[str, object]]:
        normalized: list[dict[str, object]] = []
        for item in items:
            if isinstance(item, dict):
                normalized.append({str(key): value for key, value in item.items()})
            elif isinstance(item, str):
                normalized.append({"path": item, "name": Path(item).name})
        return normalized

    @staticmethod
    def _active_resource_from_compiled(compiled: CompiledIntent) -> ResourceResolution | None:
        for resource in compiled.resolved_resources.values():
            if not isinstance(resource, dict):
                continue
            selected = str(resource.get("selected", "")).strip()
            query = str(resource.get("query", "")).strip() or (Path(selected).name if selected else "")
            kind = str(resource.get("kind", "")).strip() or ("folder" if selected and Path(selected).is_dir() else "file")
            if selected:
                return ResourceResolution(kind, query or selected, "RESOLVED", (selected,), selected)
        return None

    @staticmethod
    def _browser_capability_request(compiled: CompiledIntent) -> dict[str, object]:
        url = ""
        for resource in compiled.resolved_resources.values():
            if isinstance(resource, dict):
                selected = str(resource.get("selected", "")).strip()
                if selected.startswith(("http://", "https://")):
                    url = selected
                    break
        if compiled.intent == ConversationIntent.OPEN_APPLICATION.value:
            app_name = str(compiled.entities.get("application_name", "")).strip() or str(compiled.entities.get("target_name", "")).strip()
            return {"intent": "OPEN_PUBLIC_URL", "url": url or "about:blank", "application": app_name or "browser", "requires_confirmation": compiled.confirmation_required}
        if not url:
            url = str(compiled.entities.get("url", ""))
        intent = "OPEN_PUBLIC_URL"
        if "search" in compiled.intent or "search" in " ".join(compiled.capabilities_required).casefold():
            intent = "SEARCH_WEB"
        return {"intent": intent, "url": url, "requires_confirmation": compiled.confirmation_required}

    @staticmethod
    def _filesystem_capability_request(compiled: CompiledIntent) -> dict[str, object]:
        selected = next((str(resource.get("selected", "")) for resource in compiled.resolved_resources.values() if isinstance(resource, dict) and resource.get("selected")), "")
        if compiled.intent == ConversationIntent.INSPECT_FOLDER.value:
            return {"intent": "LIST_DIRECTORY", "location": "workspace", "path": selected, "recursive": True, "requires_confirmation": compiled.confirmation_required}
        if compiled.intent == ConversationIntent.COMPARE_DOCUMENTS.value:
            paths = [str(resource.get("selected", "")) for resource in compiled.resolved_resources.values() if isinstance(resource, dict) and resource.get("selected")]
            return {"intent": "MULTI_ACTION", "objective": compiled.plain_summary, "paths": paths[:2], "requires_confirmation": compiled.confirmation_required}
        if compiled.intent == ConversationIntent.CREATE_DOCUMENT.value:
            return {"intent": "CREATE_MARKDOWN", "location": "workspace", "name": Path(selected).name if selected else "nuovo_documento.md", "requires_confirmation": compiled.confirmation_required}
        if compiled.intent == ConversationIntent.ORGANIZE_FILES.value:
            return {"intent": "MOVE_FILE", "source": selected or "", "destination": selected or "", "requires_confirmation": compiled.confirmation_required}
        if compiled.intent == ConversationIntent.ANALYZE_ARCHIVE.value:
            return {"intent": "LIST_DIRECTORY", "location": "workspace", "recursive": True, "requires_confirmation": False}
        return {"intent": "LIST_DIRECTORY", "location": "workspace", "requires_confirmation": compiled.confirmation_required}

    @staticmethod
    def _folder_values(compiled: CompiledIntent) -> list[str]:
        values: list[str] = []
        for resource in compiled.resolved_resources.values():
            if isinstance(resource, dict):
                selected = str(resource.get("selected", "")).strip()
                if selected and Path(selected).exists():
                    values.append(selected)
        return list(dict.fromkeys(values))

    @staticmethod
    def _domain_values(compiled: CompiledIntent) -> list[str]:
        values: list[str] = []
        for resource in compiled.resolved_resources.values():
            if isinstance(resource, dict):
                selected = str(resource.get("selected", "")).strip()
                if selected.startswith(("http://", "https://")):
                    values.append(selected)
        if not values:
            for value in compiled.entities.values():
                if isinstance(value, str) and value.startswith(("http://", "https://")):
                    values.append(value)
                elif isinstance(value, list):
                    values.extend(item for item in value if isinstance(item, str) and item.startswith(("http://", "https://")))
        return list(dict.fromkeys(values))

    @staticmethod
    def _mode_for(compiled: CompiledIntent) -> str:
        if compiled.intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            return "browser"
        if compiled.intent in {ConversationIntent.CREATE_AGENT.value, ConversationIntent.DEVELOPER_TASK.value}:
            return "api"
        return "local"

    @staticmethod
    def _max_steps_for(compiled: CompiledIntent) -> int:
        return min(8, max(2, len(compiled.proposed_actions) + 1))

    @staticmethod
    def _actions_for(compiled: CompiledIntent) -> list[str]:
        actions = [str(item.get("action", item.get("worker", "show_status"))) for item in compiled.proposed_actions]
        return list(dict.fromkeys(actions))

    @staticmethod
    def _confirmations_for(compiled: CompiledIntent) -> list[str]:
        confirmations = ["filesystem", "upload", "install", "delete", "modify_remote"]
        if compiled.intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            confirmations.append("network_public")
        return confirmations

    @staticmethod
    def _stop_condition_for(compiled: CompiledIntent) -> str:
        return "obiettivo raggiunto, consenso negato, blocco o limite"

    @staticmethod
    def _title_for(compiled: CompiledIntent) -> str:
        mapping = {
            ConversationIntent.INSPECT_FOLDER.value: "Controllo cartella",
            ConversationIntent.INSPECT_FILES.value: "Controllo file",
            ConversationIntent.COMPARE_DOCUMENTS.value: "Confronto documenti",
            ConversationIntent.CREATE_DOCUMENT.value: "Creazione documento",
            ConversationIntent.ORGANIZE_FILES.value: "Riordino file",
            ConversationIntent.ANALYZE_ARCHIVE.value: "Analisi archivio",
            ConversationIntent.INSPECT_PROJECT.value: "Controllo progetto",
            ConversationIntent.BROWSER_TASK.value: "Controllo pagina web",
            ConversationIntent.OPEN_APPLICATION.value: "Apertura applicazione",
            ConversationIntent.WEB_SEARCH.value: "Ricerca web",
            ConversationIntent.CREATE_AGENT.value: "Creazione assistente",
            ConversationIntent.DEVELOPER_TASK.value: "Attività sviluppatore",
        }
        return mapping.get(compiled.intent, "LCO AI")

    @staticmethod
    def _coerce_status(value: str) -> ConversationStatus:
        try:
            return ConversationStatus(value)
        except ValueError:
            if value in {"ASK_IF_NEEDED", "PLAN", "APPROVE_IF_NEEDED", "ACT", "OBSERVE", "REPLAN_OR_COMPLETE", "BLOCKED"}:
                return ConversationStatus[value]
            return ConversationStatus.UNDERSTAND

    @staticmethod
    def _name_for(state: ConversationState, compiled: CompiledIntent) -> str:
        base = IntentCompiler._friendly_name(compiled.entities)
        if compiled.intent == ConversationIntent.CREATE_AGENT.value:
            return f"Assistente {base}"
        if compiled.intent == ConversationIntent.DEVELOPER_TASK.value:
            return f"Sviluppo {base}"
        if compiled.intent in {ConversationIntent.BROWSER_TASK.value, ConversationIntent.WEB_SEARCH.value, ConversationIntent.OPEN_APPLICATION.value}:
            return f"Controllo web {base}"
        if compiled.intent == ConversationIntent.CREATE_DOCUMENT.value:
            return f"Documento {base}"
        if compiled.intent == ConversationIntent.INSPECT_FOLDER.value:
            return f"Controllo {base}"
        return state.original_objective[:60] or "LCO AI"

    @staticmethod
    def _slug(intent: str, objective: str) -> str:
        raw = f"{intent}-{objective}"
        slug = re.sub(r"[^a-z0-9]+", "-", raw.casefold()).strip("-")
        return slug[:60] or f"conversation-{uuid4().hex[:8]}"

    def _prompt(
        self,
        state: ConversationState,
        message: str,
        history: Sequence[ConversationMessage],
        resolved: dict[str, ResourceResolution],
    ) -> str:
        lines = [
            "You are LCO AI. Return ONLY JSON.",
            "Do not treat every new user message as a new objective.",
            "The current message may answer a previous question.",
            f"Supported intents: {', '.join(SUPPORTED_INTENTS)}",
            "JSON schema:",
            "{",
            '  "intent": "...",',
            '  "entities": {},',
            '  "resolved_resources": {},',
            '  "missing_information": [],',
            '  "capabilities_required": [],',
            '  "proposed_actions": [],',
            '  "write_required": false,',
            '  "confirmation_required": false,',
            '  "success_criteria": [],',
            '  "next_question": null,',
            '  "plain_summary": "",',
            '  "technical_summary": "",',
            '  "worker": ""',
            "}",
            f"Original objective: {state.original_objective or message}",
            f"Active resource: {state.active_resource_type or 'none'} | {state.active_resource_name or 'none'} | {state.active_resource_path or 'none'}",
            f"Active task: {state.active_task or 'none'}",
            f"Allowed follow-ups: {', '.join(state.allowed_follow_ups) or 'none'}",
            "Conversation history:",
        ]
        lines.extend(f"- {item.role}: {item.content}" for item in history[-8:])
        lines.append("Resolved resources:")
        if resolved:
            lines.extend(
                f"- {key}: {json.dumps(value.as_dict(), ensure_ascii=False, sort_keys=True)}"
                for key, value in resolved.items()
            )
        else:
            lines.append("- none")
        lines.append(
            "Ask exactly one question if needed, otherwise next_question must be null. "
            "Use real worker names only. Keep the answer grounded in the conversation."
        )
        return "\n".join(lines)


def conversation_preview(draft: ConversationDraft) -> str:
    """Render a user-facing summary that avoids internal capability jargon."""
    lines = [draft.summary]
    if draft.question:
        lines.extend(("", f"Domanda: {draft.question}"))
    return "\n".join(lines).strip()


ConversationOrchestrator = ConversationalOrchestrator
