from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from lco.ai import OllamaProvider, OllamaProviderConfig
from lco.local_intelligence import (
    ActiveResourceContext,
    LocalIntelligenceResourceManager,
    LocalModelRouter,
    LocalTaskKind,
    OperationalProfile,
    ResourceManagerConfig,
    TaskResourceDemand,
    select_operational_profile,
)


class CodingAgentError(RuntimeError):
    pass


class CodingAgentPhase(StrEnum):
    ANALYZE = "ANALYZE"
    PLAN = "PLAN"
    ACT = "ACT"
    OBSERVE = "OBSERVE"
    VERIFY = "VERIFY"
    RETRY = "RETRY"
    COMPLETE = "COMPLETE"
    PAUSED = "PAUSED"
    BLOCKED = "BLOCKED"


class CodingAgentRole(StrEnum):
    PLANNER = "PLANNER"
    EXECUTOR = "EXECUTOR"
    REVIEWER = "REVIEWER"


class CodingAgentActionKind(StrEnum):
    MODIFY_FILE = "modify_file"
    RUN_COMMAND = "run_command"
    READ_FILE = "read_file"
    NOOP = "noop"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, StrEnum):
        return value.value
    return value


def _safe_relative(path: str) -> Path:
    candidate = Path(path)
    if candidate.is_absolute() or any(part in {"..", ""} for part in candidate.parts):
        raise CodingAgentError(f"unsafe workspace path: {path}")
    return candidate


@dataclass(frozen=True)
class WorkspaceSymbol:
    name: str
    kind: str
    line: int | None = None


@dataclass(frozen=True)
class WorkspaceFileRecord:
    path: str
    size: int
    line_count: int
    symbols: tuple[WorkspaceSymbol, ...] = ()
    preview: str = ""


@dataclass(frozen=True)
class RepoMap:
    root: str
    files: tuple[WorkspaceFileRecord, ...]
    top_level_dirs: tuple[str, ...]
    git_status: str = ""
    git_diff: str = ""
    search_terms: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "files": [
                {
                    "path": item.path,
                    "size": item.size,
                    "line_count": item.line_count,
                    "preview": item.preview,
                    "symbols": [asdict(symbol) for symbol in item.symbols],
                }
                for item in self.files
            ],
            "top_level_dirs": list(self.top_level_dirs),
            "git_status": self.git_status,
            "git_diff": self.git_diff,
            "search_terms": list(self.search_terms),
        }


@dataclass(frozen=True)
class WorkspaceSearchResult:
    path: str
    line: int
    text: str
    score: int


@dataclass(frozen=True)
class CommandResult:
    command_id: str
    command: tuple[str, ...]
    stdout: str
    stderr: str
    exit_code: int | None
    duration_ms: float
    allowed: bool
    description: str


@dataclass(frozen=True)
class PatchResult:
    path: str
    backup_path: str
    before_hash: str
    after_hash: str
    bytes_written: int


@dataclass(frozen=True)
class CodingAgentAction:
    action_id: str
    kind: CodingAgentActionKind
    target: str
    content: str = ""
    command: tuple[str, ...] = ()
    rationale: str = ""
    expected_postconditions: tuple[str, ...] = ()
    requested_tests: tuple[str, ...] = ()
    requires_confirmation: bool = True
    allowed_paths: tuple[str, ...] = ()
    allowed_commands: tuple[str, ...] = ()

    def validate(self, workspace: Path) -> "CodingAgentAction":
        if not self.action_id.strip() or not self.rationale.strip():
            raise CodingAgentError("action id and rationale are required")
        if self.kind is CodingAgentActionKind.MODIFY_FILE:
            target = _safe_relative(self.target)
            (workspace / target).resolve()
            if not self.content:
                raise CodingAgentError("modify_file requires replacement content")
        elif self.kind is CodingAgentActionKind.RUN_COMMAND:
            if not self.command:
                raise CodingAgentError("run_command requires a command")
            if self.allowed_commands and self.command[0] not in self.allowed_commands:
                raise CodingAgentError(f"command not allowlisted: {self.command[0]}")
        elif self.kind is CodingAgentActionKind.READ_FILE:
            if not self.target:
                raise CodingAgentError("read_file requires a target")
            _safe_relative(self.target)
        if self.allowed_paths:
            normalized_target = self.target.replace("\\", "/")
            if not any(normalized_target.startswith(path.replace("\\", "/")) for path in self.allowed_paths):
                raise CodingAgentError("target outside allowed paths")
        return self


@dataclass(frozen=True)
class CodingAgentPlan:
    task_id: str
    objective: str
    workspace: str
    model: str
    role: CodingAgentRole
    phase: CodingAgentPhase
    summary: str
    action: CodingAgentAction
    context_files: tuple[str, ...]
    allowed_commands: tuple[str, ...]
    allowed_roots: tuple[str, ...]
    max_steps: int
    retry_limit: int
    budget_minutes: float
    citations: tuple[str, ...] = ()
    prompt_preview: str = ""

    def validate(self) -> "CodingAgentPlan":
        if not self.task_id.strip() or not self.objective.strip():
            raise CodingAgentError("task id and objective are required")
        if self.max_steps < 1 or self.retry_limit < 0 or self.budget_minutes <= 0:
            raise CodingAgentError("invalid plan budget")
        if not self.context_files:
            raise CodingAgentError("plan context cannot be empty")
        return self

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["role"] = self.role.value
        payload["phase"] = self.phase.value
        payload["action"]["kind"] = self.action.kind.value
        return payload


@dataclass(frozen=True)
class CodingAgentObservation:
    command_result: CommandResult | None
    git_status: str
    git_diff: str
    files_changed: tuple[str, ...]
    tests: tuple[str, ...]
    errors: tuple[str, ...]
    elapsed_ms: float

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        if self.command_result is not None:
            payload["command_result"] = asdict(self.command_result)
        return payload


@dataclass(frozen=True)
class CodingAgentReview:
    approved: bool
    status: CodingAgentPhase
    reason: str
    remaining_risks: tuple[str, ...] = ()
    next_action: str = ""
    reviewer_output: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self) | {"status": self.status.value}


@dataclass
class CodingAgentState:
    task_id: str
    objective: str
    workspace: str
    model: str
    phase: CodingAgentPhase = CodingAgentPhase.ANALYZE
    step_index: int = 0
    completed_steps: list[str] = field(default_factory=list)
    pending_steps: list[str] = field(default_factory=list)
    modified_files: list[str] = field(default_factory=list)
    commands: list[dict[str, Any]] = field(default_factory=list)
    diffs: list[dict[str, Any]] = field(default_factory=list)
    tests: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    next_action: str = ""
    budget_minutes: float = 30.0
    max_steps: int = 12
    retry_limit: int = 2
    paused: bool = False
    crashed: bool = False
    last_plan: dict[str, Any] = field(default_factory=dict)
    last_observation: dict[str, Any] = field(default_factory=dict)
    last_review: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def snapshot(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["phase"] = self.phase.value
        return payload


@dataclass(frozen=True)
class CodingAgentRunResult:
    task_id: str
    status: CodingAgentPhase
    state: CodingAgentState
    plan: CodingAgentPlan | None
    observation: CodingAgentObservation | None
    review: CodingAgentReview | None
    prompt_preview: str
    summary: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status.value,
            "state": self.state.snapshot(),
            "plan": self.plan.as_dict() if self.plan else None,
            "observation": self.observation.as_dict() if self.observation else None,
            "review": self.review.as_dict() if self.review else None,
            "prompt_preview": self.prompt_preview,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class CodingAgentConfig:
    workspace: Path
    state_dir: Path
    model: str = "gemma3:12b"
    endpoint: str = "http://localhost:11434"
    max_steps: int = 12
    retry_limit: int = 2
    max_files: int = 64
    budget_minutes: float = 30.0
    command_timeout_seconds: float = 300.0
    allowed_commands: tuple[str, ...] = (
        "git-status",
        "git-diff",
        "compileall",
        "pytest",
        "ruff",
        "mypy",
        "build",
    )
    allowed_roots: tuple[Path, ...] = ()


@dataclass(frozen=True)
class CodingAgentAnalysis:
    task_id: str
    objective: str
    model: str
    workspace: str
    repo_map: RepoMap
    plan_prompt: str
    reviewer_prompt: str
    prompt_preview: str
    valid: bool
    reason: str
    risks: tuple[str, ...]
    plan: CodingAgentPlan | None = None

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["repo_map"] = self.repo_map.as_dict()
        if self.plan is not None:
            payload["plan"] = self.plan.as_dict()
        return payload


class CodingAgentStateStore:
    def __init__(self, root: Path, task_id: str) -> None:
        self.root = root / task_id
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path = self.root / "state.json"
        self.history_path = self.root / "history.jsonl"
        self.audit_path = self.root / "audit.jsonl"
        self.plans_path = self.root / "plans"
        self.plans_path.mkdir(parents=True, exist_ok=True)
        self.backups_path = self.root / "backups"
        self.backups_path.mkdir(parents=True, exist_ok=True)

    def save(self, state: CodingAgentState) -> Path:
        state.updated_at = time.time()
        temp = self.state_path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(state.snapshot(), indent=2, sort_keys=True), encoding="utf-8")
        temp.replace(self.state_path)
        return self.state_path

    def load(self) -> CodingAgentState | None:
        if not self.state_path.exists():
            return None
        data = json.loads(self.state_path.read_text(encoding="utf-8"))
        data["phase"] = CodingAgentPhase(data["phase"])
        return CodingAgentState(**data)

    def append_history(self, payload: dict[str, Any]) -> None:
        with self.history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")

    def append_audit(self, payload: dict[str, Any]) -> None:
        with self.audit_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")

    def save_plan(self, plan: CodingAgentPlan) -> Path:
        target = self.plans_path / f"{plan.task_id}-{plan.phase.value.lower()}-{uuid4().hex[:8]}.json"
        target.write_text(json.dumps(plan.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
        return target

    def save_backup(self, path: Path, content: bytes) -> Path:
        encoded = "__".join(path.parts)
        target = self.backups_path / f"{encoded}__{uuid4().hex}.bak"
        target.write_bytes(content)
        return target

    def load_backups(self) -> tuple[Path, ...]:
        return tuple(sorted(self.backups_path.glob("*.bak")))


class CodeWorkspaceWorker:
    def __init__(
        self,
        workspace: Path,
        state_dir: Path,
        *,
        allowed_commands: tuple[str, ...] = (),
        runner: Callable[[list[str], Path, float], CommandResult] | None = None,
    ) -> None:
        self.workspace = workspace.resolve()
        self.state_dir = state_dir
        self.allowed_commands = allowed_commands or (
            "git-status",
            "git-diff",
            "compileall",
            "pytest",
            "ruff",
            "mypy",
            "build",
        )
        self.runner = runner or self._run_subprocess
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.backups_path = self.state_dir / "backups"
        self.backups_path.mkdir(parents=True, exist_ok=True)

    def _is_within_workspace(self, path: Path) -> bool:
        try:
            path.resolve().relative_to(self.workspace)
            return True
        except ValueError:
            return False

    def _repo_files(self) -> list[Path]:
        files = [
            path
            for path in self.workspace.rglob("*")
            if path.is_file()
            and not any(part in {"__pycache__", ".git", ".lco-state", ".pytest_cache", "build", "dist", ".mypy_cache", ".ruff_cache"} for part in path.parts)
        ]
        return sorted(files)

    def _parse_symbols(self, path: Path) -> tuple[WorkspaceSymbol, ...]:
        if path.suffix.lower() != ".py":
            return ()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            return ()
        symbols: list[WorkspaceSymbol] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.append(
                    WorkspaceSymbol(
                        node.name,
                        type(node).__name__,
                        getattr(node, "lineno", None),
                    )
                )
        return tuple(symbols)

    def read_file(self, relative_path: str, limit: int = 4000) -> str:
        path = (self.workspace / _safe_relative(relative_path)).resolve()
        if not self._is_within_workspace(path):
            raise CodingAgentError("path outside workspace")
        text = path.read_text(encoding="utf-8")
        return text[:limit]

    def search(self, term: str, *, limit: int = 8) -> tuple[WorkspaceSearchResult, ...]:
        needle = term.casefold().strip()
        if not needle:
            return ()
        matches: list[WorkspaceSearchResult] = []
        for path in self._repo_files():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for line_no, line in enumerate(text.splitlines(), 1):
                if needle in line.casefold():
                    matches.append(
                        WorkspaceSearchResult(
                            str(path.relative_to(self.workspace)),
                            line_no,
                            line[:240],
                            max(1, 100 - abs(len(line) - len(term))),
                        )
                    )
                    if len(matches) >= limit:
                        return tuple(matches)
                    break
        return tuple(matches)

    def repo_map(self, *, objective: str = "", max_files: int = 64, max_chars: int = 12000) -> RepoMap:
        files: list[WorkspaceFileRecord] = []
        used = 0
        selected_paths = self._select_paths(objective, max_files)
        for path in selected_paths:
            if not path.exists():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            rel = str(path.relative_to(self.workspace))
            preview = text[:280].replace("\r", " ").replace("\n", " ")
            record = WorkspaceFileRecord(
                rel,
                path.stat().st_size,
                len(text.splitlines()) or 1,
                self._parse_symbols(path),
                preview,
            )
            size = len(preview)
            if used + size > max_chars:
                break
            files.append(record)
            used += size
        git_status = self.git_status()
        git_diff = self.git_diff()
        top_level_dirs = tuple(sorted({path.parts[0] for path in selected_paths if len(path.parts) > 1}))
        return RepoMap(str(self.workspace), tuple(files), top_level_dirs, git_status, git_diff, tuple(term for term in self._objective_terms(objective)))

    def _select_paths(self, objective: str, max_files: int) -> list[Path]:
        terms = self._objective_terms(objective)
        if not terms:
            return self._repo_files()[:max_files]
        scores: list[tuple[int, Path]] = []
        for path in self._repo_files():
            score = 0
            lower = str(path).casefold()
            for term in terms:
                if term in lower:
                    score += 2
            if path.suffix == ".py":
                try:
                    text = path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    text = ""
                for term in terms:
                    if term in text.casefold():
                        score += 3
                if any(term in symbol.name.casefold() for symbol in self._parse_symbols(path) for term in terms):
                    score += 2
            if score:
                scores.append((score, path))
        ordered = [path for _, path in sorted(scores, key=lambda item: (-item[0], str(item[1])))]
        if len(ordered) < max_files:
            for path in self._repo_files():
                if path not in ordered:
                    ordered.append(path)
                if len(ordered) >= max_files:
                    break
        return ordered[:max_files]

    @staticmethod
    def _objective_terms(objective: str) -> tuple[str, ...]:
        terms = [
            re.sub(r"[^a-z0-9]+", "", part.casefold())
            for part in re.split(r"\s+", objective)
            if len(part) >= 3
        ]
        return tuple(dict.fromkeys(term for term in terms if term))

    def git_status(self) -> str:
        if not (self.workspace / ".git").exists():
            return ""
        return self._run_simple(["git", "status", "--short"]).stdout.strip()

    def git_diff(self) -> str:
        if not (self.workspace / ".git").exists():
            return ""
        return self._run_simple(["git", "diff", "--stat"]).stdout.strip()

    def apply_text_patch(self, relative_path: str, content: str, *, reason: str = "") -> PatchResult:
        path = (self.workspace / _safe_relative(relative_path)).resolve()
        if not self._is_within_workspace(path):
            raise CodingAgentError("path outside workspace")
        if path.exists():
            before = path.read_bytes()
        else:
            before = b""
        proposed = content.encode("utf-8")
        if proposed.replace(b"\r\n", b"\n") == before.replace(b"\r\n", b"\n"):
            raise CodingAgentError("patch has no material change")
        encoded = "__".join(path.relative_to(self.workspace).parts)
        backup = self.backups_path / f"{encoded}__{uuid4().hex}.bak"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(before)
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(content, encoding="utf-8")
        temp.replace(path)
        after = path.read_bytes()
        return PatchResult(
            str(path.relative_to(self.workspace)),
            str(backup),
            sha256(before).hexdigest(),
            sha256(after).hexdigest(),
            len(after),
        )

    def restore_patch(self, patch: PatchResult) -> None:
        target = self.workspace / _safe_relative(patch.path)
        backup = Path(patch.backup_path)
        if not backup.exists():
            raise CodingAgentError("backup file missing")
        target.write_bytes(backup.read_bytes())

    def _run_simple(self, command: list[str], timeout: float = 30.0) -> CommandResult:
        return self.runner(command, self.workspace, timeout)

    def run_allowed(self, command_name: str, arguments: tuple[str, ...] = (), *, timeout: float = 300.0) -> CommandResult:
        if command_name not in self.allowed_commands:
            raise CodingAgentError(f"command not allowlisted: {command_name}")
        self._validate_command_arguments(arguments)
        command = self._build_command(command_name, arguments)
        return self.runner(command, self.workspace, timeout)

    def _validate_command_arguments(self, arguments: tuple[str, ...]) -> None:
        for argument in arguments:
            if not argument or argument.startswith("-"):
                continue
            candidate = Path(argument)
            if candidate.is_absolute() or ".." in candidate.parts:
                raise CodingAgentError(f"outside-workspace argument rejected: {argument}")

    def _build_command(self, command_name: str, arguments: tuple[str, ...]) -> list[str]:
        if command_name == "git-status":
            return ["git", "status", "--short"]
        if command_name == "git-diff":
            return ["git", "diff", "--stat"]
        if command_name == "compileall":
            return [sys.executable, "-m", "compileall", "-q", "."]
        if command_name == "pytest":
            return [sys.executable, "-m", "pytest", *arguments]
        if command_name == "ruff":
            return [sys.executable, "-m", "ruff", "check", *arguments]
        if command_name == "mypy":
            return [sys.executable, "-m", "mypy", *arguments]
        if command_name == "build":
            return [sys.executable, "-m", "build"]
        raise CodingAgentError(f"unsupported allowlisted command: {command_name}")

    def _run_subprocess(self, command: list[str], cwd: Path, timeout: float) -> CommandResult:
        started = time.perf_counter()
        try:
            completed = subprocess.run(
                command,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "SystemRoot": os.environ.get("SystemRoot", ""),
                    "COMSPEC": os.environ.get("COMSPEC", ""),
                    "TEMP": os.environ.get("TEMP", ""),
                    "TMP": os.environ.get("TMP", ""),
                    "USERPROFILE": os.environ.get("USERPROFILE", ""),
                    "PYTHONUTF8": "1",
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONPATH": os.environ.get("PYTHONPATH", ""),
                },
            )
            return CommandResult(
                command_id=uuid4().hex,
                command=tuple(command),
                stdout=(completed.stdout or "")[:12000],
                stderr=(completed.stderr or "")[:8000],
                exit_code=completed.returncode,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                allowed=True,
                description=" ".join(command[:3]),
            )
        except subprocess.TimeoutExpired as exc:
            return CommandResult(
                command_id=uuid4().hex,
                command=tuple(command),
                stdout=(exc.stdout or "")[:12000] if isinstance(exc.stdout, str) else str(exc),
                stderr=(exc.stderr or "")[:8000] if isinstance(exc.stderr, str) else "",
                exit_code=None,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                allowed=True,
                description=" ".join(command[:3]),
            )

    def load_backups(self) -> tuple[Path, ...]:
        return tuple(sorted(self.backups_path.glob("*.bak")))


class CodingContextManager:
    def __init__(self, worker: CodeWorkspaceWorker, max_files: int = 12, max_chars: int = 12000) -> None:
        self.worker = worker
        self.max_files = max_files
        self.max_chars = max_chars
        self.active_context = ActiveResourceContext(worker.workspace)

    def build(self, objective: str, *, errors: tuple[str, ...] = (), modified_files: tuple[str, ...] = ()) -> dict[str, Any]:
        repo_map = self.worker.repo_map(objective=objective, max_files=self.max_files, max_chars=self.max_chars)
        selected = {
            item.path: item
            for item in repo_map.files
        }
        for path in modified_files:
            normalized = path.replace("\\", "/")
            if normalized not in selected:
                try:
                    text = self.worker.read_file(normalized, limit=4000)
                except (OSError, CodingAgentError):
                    continue
                selected[normalized] = WorkspaceFileRecord(
                    normalized,
                    len(text.encode("utf-8")),
                    len(text.splitlines()) or 1,
                    (),
                    text[:280].replace("\r", " ").replace("\n", " "),
                )
        working_set = self.active_context.select(
            objective,
            max_records=self.max_files,
            max_characters=self.max_chars,
            required_paths=modified_files,
        )
        return {
            "objective": objective,
            "repo_map": repo_map.as_dict(),
            "files": [asdict(item) | {"symbols": [asdict(symbol) for symbol in item.symbols]} for item in selected.values()],
            "errors": list(dict.fromkeys(error for error in errors if error.strip())),
            "modified_files": list(dict.fromkeys(modified_files)),
            "active_resource_context": working_set.as_dict(),
            "summary": {
                "file_count": len(selected),
                "error_count": len(errors),
                "workspace": str(self.worker.workspace),
            },
        }


class CodingAgentPromptBuilder:
    def __init__(self, allowed_commands: tuple[str, ...]) -> None:
        self.allowed_commands = allowed_commands

    def planner_prompt(self, task_id: str, objective: str, context: dict[str, Any]) -> str:
        return json.dumps(
            {
                "role": "PLANNER",
                "schema": "lco.coding-agent.plan.v1",
                "task_id": task_id,
                "objective": objective,
                "allowed_commands": list(self.allowed_commands),
                "context": context,
                "required_output": {
                    "action": {
                        "kind": "modify_file | run_command | read_file | noop",
                        "target": "workspace-relative path",
                        "content": "full replacement content for modify_file",
                        "command": ["one allowlisted command", "optional arguments"],
                        "requested_tests": ["allowlisted test command"],
                        "expected_postconditions": ["verifiable condition"],
                        "requires_confirmation": True,
                    },
                    "summary": "short plan",
                    "citations": ["workspace-relative source or test path"],
                    "risks": ["specific risk"],
                },
                "instructions": [
                    "Return JSON only.",
                    "Propose one concrete action only.",
                    "Prefer modify_file for source fixes and run_command for verification.",
                    "Do not invent capabilities or commands outside the allowlist.",
                    "Include citations from repo map entries and file paths.",
                    "When previous_review is present, address its concrete findings and do not repeat an unchanged action.",
                    "Use the exact required_output keys.",
                    "Do not use noop while the objective has an unresolved implementation or failing test.",
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )

    def executor_prompt(self, plan: CodingAgentPlan, context: dict[str, Any]) -> str:
        return json.dumps(
            {
                "role": "EXECUTOR",
                "schema": "lco.coding-agent.action.v1",
                "plan": plan.as_dict(),
                "context": context,
                "required_output": {
                    "action": {
                        "kind": "modify_file | run_command | read_file | noop",
                        "target": "workspace-relative path",
                        "content": "full replacement content for modify_file",
                        "command": ["one allowlisted command", "optional arguments"],
                        "requested_tests": ["allowlisted test command"],
                        "expected_postconditions": ["verifiable condition"],
                        "requires_confirmation": True,
                    },
                    "summary": "short string",
                },
                "instructions": [
                    "Return JSON only.",
                    "Convert the plan into exactly one executable action.",
                    "The action must stay inside the approved workspace and allowlist.",
                    "No shell injection and no extra actions.",
                    "Use the exact required_output keys and one of the listed kind values.",
                    "If the planner action is noop but the objective is unresolved, use planner_proposal and source evidence to produce the required concrete action.",
                    "Do not use noop unless the acceptance conditions are already verified.",
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )

    def reviewer_prompt(self, plan: CodingAgentPlan, observation: CodingAgentObservation, review_context: dict[str, Any]) -> str:
        return json.dumps(
            {
                "role": "REVIEWER",
                "schema": "lco.coding-agent.review.v1",
                "plan": plan.as_dict(),
                "observation": observation.as_dict(),
                "review_context": review_context,
                "required_output": {
                    "approved": "boolean",
                    "status": "COMPLETE or RETRY",
                    "reason": "short string",
                    "remaining_risks": ["string"],
                    "next_action": "string",
                },
                "instructions": [
                    "Return JSON only.",
                    "Approve only if the post-conditions and tests are satisfied.",
                    "Reject if evidence is missing, changes are outside scope, or output is incoherent.",
                    "Use the exact required_output keys.",
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )

    def critic_prompt(
        self,
        plan: CodingAgentPlan,
        observation: CodingAgentObservation,
        reviewer_result: dict[str, Any],
    ) -> str:
        return json.dumps(
            {
                "role": "CRITIC",
                "schema": "lco.coding-agent.critic.v1",
                "objective": plan.objective,
                "acceptance": list(plan.action.expected_postconditions),
                "observation": observation.as_dict(),
                "reviewer_result": reviewer_result,
                "instructions": [
                    "Return JSON only.",
                    "Independently search for regressions, missing tests and edge cases.",
                    "Return decision PASS or REJECT, reason and missing_tests.",
                    "Do not treat the reviewer approval as evidence.",
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )


class CodingAgentPersistence:
    def __init__(self, root: Path, task_id: str) -> None:
        self.root = root
        self.store = CodingAgentStateStore(root, task_id)

    def save(self, state: CodingAgentState) -> None:
        self.store.save(state)

    def load(self) -> CodingAgentState | None:
        return self.store.load()

    def append_history(self, payload: dict[str, Any]) -> None:
        self.store.append_history(payload)

    def append_audit(self, payload: dict[str, Any]) -> None:
        self.store.append_audit(payload)

    def save_plan(self, plan: CodingAgentPlan) -> Path:
        return self.store.save_plan(plan)


class CodingAgentRuntime:
    def __init__(
        self,
        workspace: Path,
        *,
        state_dir: Path | None = None,
        provider: Any | None = None,
        model: str | None = None,
        max_steps: int = 12,
        retry_limit: int = 2,
        max_files: int = 64,
        budget_minutes: float = 30.0,
        command_timeout_seconds: float = 300.0,
        allowed_commands: tuple[str, ...] = (),
    ) -> None:
        self.workspace = workspace.resolve()
        self.state_dir = state_dir or self.workspace / ".lco-state" / "coding-agent"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        provider_config = OllamaProviderConfig.from_env()
        if model:
            provider_config = OllamaProviderConfig(
                provider_config.endpoint,
                model,
                provider_config.timeout_seconds,
                provider_config.retries,
                provider_config.temperature,
                provider_config.max_tokens,
            )
        self._provider_supplied = provider is not None
        self._model_explicit = model is not None
        self._resource_manager = LocalIntelligenceResourceManager(
            ResourceManagerConfig(
                state_path=self.state_dir / "hardware-profile.json",
                ollama_endpoint=provider_config.endpoint,
            )
        )
        self._model_router = LocalModelRouter(
            self._resource_manager,
            self.state_dir / "model-benchmarks.json",
            preferred_model="gemma3:12b",
        )
        self._operational_profile = OperationalProfile.BALANCED
        self._runtime_options: dict[str, int | float] = {}
        if provider is None and model is None:
            try:
                observed = self._resource_manager.refresh(
                    task_demand=TaskResourceDemand(
                        LocalTaskKind.CODING, complexity=3
                    )
                )
                routing = self._model_router.route(
                    TaskResourceDemand(LocalTaskKind.CODING, complexity=3),
                    self._operational_profile,
                    observed,
                )
                provider_config = OllamaProviderConfig(
                    provider_config.endpoint,
                    routing.selected_model,
                    routing.options.timeout_seconds,
                    provider_config.retries,
                    routing.options.temperature,
                    routing.options.num_predict,
                )
                self._runtime_options = routing.options.provider_options()
            except (OSError, RuntimeError, ValueError):
                pass
        self.provider = provider or OllamaProvider(provider_config)
        self.config = CodingAgentConfig(
            self.workspace,
            self.state_dir,
            model or provider_config.model,
            provider_config.endpoint,
            max_steps,
            retry_limit,
            max_files,
            budget_minutes,
            command_timeout_seconds,
            allowed_commands or (
                "git-status",
                "git-diff",
                "compileall",
                "pytest",
                "ruff",
                "mypy",
                "build",
            ),
            (self.workspace,),
        )
        self.worker = CodeWorkspaceWorker(
            self.workspace,
            self.state_dir,
            allowed_commands=self.config.allowed_commands,
        )
        self.context = CodingContextManager(self.worker, max_files=max_files)
        self.prompts = CodingAgentPromptBuilder(self.config.allowed_commands)
        self.task_id = self._active_task_id() or f"agent-{uuid4().hex[:12]}"
        self.persistence = CodingAgentPersistence(self.state_dir, self.task_id)
        self.state = CodingAgentState(
            task_id=self.task_id,
            objective="",
            workspace=str(self.workspace),
            model=self.config.model,
            max_steps=max_steps,
            retry_limit=retry_limit,
            budget_minutes=budget_minutes,
        )
        restored = self.persistence.load()
        if restored is not None:
            self.state = restored
            self.task_id = restored.task_id
            self.persistence = CodingAgentPersistence(self.state_dir, self.task_id)
            self._persist_active_task()
        self._current_plan: CodingAgentPlan | None = None
        self._last_observation: CodingAgentObservation | None = None
        self._last_review: CodingAgentReview | None = None
        self._approval_required = True
        self._attempts = 0

    def start(self, objective: str, *, approval_required: bool = True) -> CodingAgentState:
        self.state.objective = objective.strip()
        self._operational_profile = select_operational_profile(objective)
        self._retune_for_objective(objective)
        self.state.phase = CodingAgentPhase.ANALYZE
        self._approval_required = approval_required
        self._persist_active_task()
        self._save()
        return self.state

    def analyze(self, objective: str) -> CodingAgentAnalysis:
        context = self.context.build(objective)
        if self.state.last_review:
            context["previous_review"] = self.state.last_review
            context["previous_observation"] = self.state.last_observation
        planner_prompt = self.prompts.planner_prompt(self.task_id, objective, context)
        executor_payload = ""
        try:
            planner_payload = self._call_model(planner_prompt)
            planner_data = self._decode_json(planner_payload)
            context["planner_proposal"] = planner_data
            plan = self._plan_from_planner_json(planner_data, objective, context)
            executor_prompt = self.prompts.executor_prompt(plan, context)
            executor_payload = self._call_model(executor_prompt)
            executor_data = self._decode_json(executor_payload)
            action = self._action_from_json(executor_data)
            plan = replace(
                plan,
                action=action,
                summary=str(executor_data.get("summary") or plan.summary),
                prompt_preview=planner_prompt[:1000],
            ).validate()
            valid = True
            reason = "analysis ready"
            risks = tuple(str(item) for item in planner_data.get("risks", [])) if isinstance(planner_data, dict) else ()
        except Exception as exc:
            plan = None
            valid = False
            reason = str(exc)
            risks = (type(exc).__name__,)
            self.state.errors.append(
                f"analysis: {type(exc).__name__}: {str(exc)[:500]}"
                + (
                    f"; executor_response={executor_payload[:300]}"
                    if executor_payload
                    else ""
                )
            )
        analysis = CodingAgentAnalysis(
            self.task_id,
            objective,
            self.config.model,
            str(self.workspace),
            RepoMap(
                context["repo_map"]["root"],
                tuple(
                    WorkspaceFileRecord(
                        file["path"],
                        int(file["size"]),
                        int(file["line_count"]),
                        tuple(
                            WorkspaceSymbol(symbol["name"], symbol["kind"], symbol.get("line"))
                            for symbol in file.get("symbols", [])
                        ),
                        str(file.get("preview", "")),
                    )
                    for file in context["repo_map"]["files"]
                ),
                tuple(context["repo_map"].get("top_level_dirs", [])),
                str(context["repo_map"].get("git_status", "")),
                str(context["repo_map"].get("git_diff", "")),
                tuple(context["repo_map"].get("search_terms", [])),
            ),
            planner_prompt,
            self.prompts.reviewer_prompt(
                plan
                if plan is not None
                else CodingAgentPlan(
                    self.task_id,
                    objective,
                    str(self.workspace),
                    self.config.model,
                    CodingAgentRole.PLANNER,
                    CodingAgentPhase.PLAN,
                    "fallback plan",
                    CodingAgentAction(
                        "fallback",
                        CodingAgentActionKind.NOOP,
                        "",
                        rationale="fallback",
                        requires_confirmation=False,
                    ),
                    (),
                    self.config.allowed_commands,
                    (str(self.workspace),),
                    self.config.max_steps,
                    self.config.retry_limit,
                    self.config.budget_minutes,
                ),
                CodingAgentObservation(None, "", "", (), (), (), 0.0),
                context,
            ),
            plan.prompt_preview if plan is not None else planner_prompt[:1000],
            valid,
            reason,
            risks,
            plan,
        )
        self.state.phase = CodingAgentPhase.PLAN if valid else CodingAgentPhase.BLOCKED
        self.state.last_plan = analysis.plan.as_dict() if analysis.plan else {}
        self._save()
        return analysis

    def plan(self, objective: str) -> CodingAgentPlan:
        analysis = self.analyze(objective)
        if not analysis.valid or analysis.plan is None:
            raise CodingAgentError(analysis.reason)
        self._current_plan = analysis.plan
        return analysis.plan

    def _call_model(self, prompt: str) -> str:
        structured = getattr(self.provider, "generate_structured", None)
        if callable(structured):
            try:
                return structured(prompt, self._runtime_options)
            except TypeError:
                return structured(prompt)
        try:
            return self.provider.generate(prompt, self._runtime_options)
        except TypeError:
            return self.provider.generate(prompt)

    def _retune_for_objective(self, objective: str) -> None:
        if self._provider_supplied:
            return
        complexity = 5 if self._operational_profile is OperationalProfile.MAXIMUM_QUALITY else 3
        demand = TaskResourceDemand(
            LocalTaskKind.CODING,
            complexity=complexity,
            input_characters=len(objective),
            file_count=self.config.max_files,
            expected_output_tokens=500,
        )
        try:
            observed = self._resource_manager.refresh(task_demand=demand)
            routing = self._model_router.route(
                demand, self._operational_profile, observed
            )
        except (OSError, RuntimeError, ValueError):
            return
        base = OllamaProviderConfig.from_env()
        self._runtime_options = routing.options.provider_options()
        selected_model = (
            self.config.model if self._model_explicit else routing.selected_model
        )
        self.provider = OllamaProvider(
            OllamaProviderConfig(
                base.endpoint,
                selected_model,
                routing.options.timeout_seconds,
                0,
                routing.options.temperature,
                routing.options.num_predict,
            )
        )
        self.config = replace(self.config, model=selected_model)
        self.state.model = selected_model

    def _decode_json(self, payload: str) -> dict[str, Any]:
        text = payload.strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text.split("\n", 1)[-1]
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start < 0 or end <= start:
                raise
            data = json.loads(text[start : end + 1])
        if not isinstance(data, dict):
            raise CodingAgentError("LCO AI response must be a JSON object")
        return data

    def _apply_line_changes(self, target: str, changes: Any) -> str:
        path = self.workspace / _safe_relative(target)
        if not path.exists():
            raise CodingAgentError(f"target file missing: {target}")
        if not isinstance(changes, list) or not changes:
            raise CodingAgentError("modify_file requires patch changes or content")
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        for change in changes:
            if not isinstance(change, dict):
                continue
            line_number = int(change.get("line_number") or change.get("line") or 0)
            new_content = change.get("new_content") or change.get("content") or ""
            if line_number < 1 or line_number > len(lines):
                raise CodingAgentError("invalid patch line number")
            if not isinstance(new_content, str) or not new_content.strip():
                raise CodingAgentError("invalid patch content")
            original = lines[line_number - 1]
            indent_match = re.match(r"[ \t]*", original)
            indent = indent_match.group(0) if indent_match is not None else ""
            stripped = new_content.strip("\r\n")
            stripped = stripped.lstrip(" \t")
            lines[line_number - 1] = indent + stripped
            if not lines[line_number - 1].endswith("\n"):
                lines[line_number - 1] += "\n"
        return "".join(lines)

    def _plan_from_planner_json(
        self, data: dict[str, Any], objective: str, context: dict[str, Any]
    ) -> CodingAgentPlan:
        try:
            action = self._action_from_json(data)
        except (CodingAgentError, ValueError):
            action = CodingAgentAction(
                action_id=str(data.get("action_id") or uuid4().hex),
                kind=CodingAgentActionKind.NOOP,
                target="",
                rationale=(
                    "planner proposal requires executor normalization"
                ),
                requires_confirmation=False,
            )
        plan = CodingAgentPlan(
            task_id=self.task_id,
            objective=objective,
            workspace=str(self.workspace),
            model=self.config.model,
            role=CodingAgentRole.PLANNER,
            phase=CodingAgentPhase.PLAN,
            summary=str(data.get("summary") or objective),
            action=action,
            context_files=tuple(
                str(item.get("path", ""))
                for item in context["files"]
                if item.get("path")
            ),
            allowed_commands=self.config.allowed_commands,
            allowed_roots=tuple(str(path) for path in self.config.allowed_roots),
            max_steps=int(data.get("max_steps", self.config.max_steps)),
            retry_limit=int(data.get("retry_limit", self.config.retry_limit)),
            budget_minutes=float(data.get("budget_minutes", self.config.budget_minutes)),
            citations=tuple(str(item) for item in data.get("citations", [])),
            prompt_preview=self.prompts.planner_prompt(self.task_id, objective, context)[:1000],
        )
        return plan.validate()

    def _action_from_json(self, data: dict[str, Any]) -> CodingAgentAction:
        raw = data.get("action") if "action" in data else data
        if isinstance(raw, str):
            raw = {**data, "kind": raw}
        if not isinstance(raw, dict):
            raise CodingAgentError("LCO AI response missing action object")
        target = str(raw.get("target") or raw.get("path") or raw.get("file_path") or "")
        content = str(raw.get("content") or raw.get("text") or "")
        command = tuple(str(item) for item in raw.get("command", []) if isinstance(item, (str, int, float))) if isinstance(raw.get("command"), list) else ()
        if not command and raw.get("command"):
            command = (str(raw.get("command")),)
        raw_kind = str(raw.get("kind") or raw.get("type") or raw.get("action") or "")
        if not raw_kind:
            if target and (
                content
                or isinstance(raw.get("new_content"), str)
                or isinstance(raw.get("changes"), list)
            ):
                raw_kind = CodingAgentActionKind.MODIFY_FILE.value
            elif command:
                raw_kind = CodingAgentActionKind.RUN_COMMAND.value
            elif target:
                raw_kind = CodingAgentActionKind.READ_FILE.value
            else:
                raise CodingAgentError(
                    "LCO AI response missing actionable kind and fields"
                )
        try:
            kind = CodingAgentActionKind(raw_kind)
        except ValueError as exc:
            raise CodingAgentError(
                f"LCO AI response has unsupported action kind: {raw_kind!r}"
            ) from exc
        if kind is CodingAgentActionKind.MODIFY_FILE and not content:
            changes = raw.get("changes")
            if isinstance(changes, list) and target:
                content = self._apply_line_changes(target, changes)
            elif isinstance(raw.get("new_content"), str):
                content = str(raw.get("new_content"))
        rationale = str(raw.get("rationale") or raw.get("reason") or raw.get("citation") or raw.get("summary") or "LCO AI generated action")
        return CodingAgentAction(
            str(raw.get("action_id") or raw.get("id") or uuid4().hex),
            kind,
            target,
            content,
            command,
            rationale,
            tuple(str(item) for item in raw.get("expected_postconditions", [])),
            tuple(str(item) for item in raw.get("requested_tests", [])),
            bool(raw.get("requires_confirmation", True)),
            tuple(str(item) for item in raw.get("allowed_paths", [])),
            tuple(str(item) for item in raw.get("allowed_commands", [])),
        ).validate(self.workspace)

    def act(
        self,
        plan: CodingAgentPlan,
        *,
        approval: bool = False,
    ) -> CodingAgentObservation:
        if not approval and self._approval_required:
            raise CodingAgentError("explicit approval is required")
        plan.validate()
        action = plan.action.validate(self.workspace)
        started = time.perf_counter()
        command_result: CommandResult | None = None
        modified: list[str] = []
        errors: list[str] = []
        try:
            if action.kind is CodingAgentActionKind.MODIFY_FILE:
                patch = self.worker.apply_text_patch(action.target, action.content, reason=action.rationale)
                modified.append(patch.path)
                self.state.modified_files.append(patch.path)
                self.state.diffs.append(asdict(patch))
            elif action.kind is CodingAgentActionKind.RUN_COMMAND:
                command_name = action.command[0]
                command_args = tuple(action.command[1:])
                command_result = self.worker.run_allowed(command_name, command_args, timeout=self.config.command_timeout_seconds)
                self.state.commands.append(asdict(command_result))
                if command_result.exit_code not in (0, None):
                    errors.append(command_result.stderr or command_result.stdout or "command failed")
            elif action.kind is CodingAgentActionKind.READ_FILE:
                _ = self.worker.read_file(action.target)
            else:
                pass
            status = self.worker.git_status()
            diff = self.worker.git_diff()
            tests = tuple(action.requested_tests)
            if not tests and action.kind is CodingAgentActionKind.MODIFY_FILE and "pytest" in self.config.allowed_commands:
                tests = ("pytest",)
            if tests and command_result is None:
                for test in tests:
                    test_result = self.worker.run_allowed(test, (), timeout=self.config.command_timeout_seconds)
                    self.state.tests.append(asdict(test_result))
                    if test_result.exit_code not in (0, None):
                        errors.append(test_result.stderr or test_result.stdout or "test failed")
                    command_result = test_result
            observation = CodingAgentObservation(
                command_result,
                status,
                diff,
                tuple(modified),
                tests,
                tuple(errors),
                round((time.perf_counter() - started) * 1000, 2),
            )
        except Exception as exc:
            observation = CodingAgentObservation(
                command_result,
                self.worker.git_status(),
                self.worker.git_diff(),
                tuple(modified),
                tuple(action.requested_tests),
                (str(exc),),
                round((time.perf_counter() - started) * 1000, 2),
            )
            errors.append(str(exc))
        self.state.phase = CodingAgentPhase.OBSERVE
        self.state.last_observation = observation.as_dict()
        self.state.errors.extend(errors)
        self.state.step_index += 1
        self.state.completed_steps.append(action.kind.value)
        self.state.next_action = "review"
        self._save()
        self._last_observation = observation
        return observation

    def review(
        self, plan: CodingAgentPlan, observation: CodingAgentObservation
    ) -> CodingAgentReview:
        context = {
            "workspace": str(self.workspace),
            "git_status": observation.git_status,
            "git_diff": observation.git_diff,
            "files_changed": list(observation.files_changed),
            "errors": list(observation.errors),
            "tests": list(observation.tests),
        }
        prompt = self.prompts.reviewer_prompt(plan, observation, context)
        try:
            payload = self._call_model(prompt)
            data = self._decode_json(payload)
            approved = bool(
                data.get(
                    "approved",
                    data.get("approve", data.get("allowed", False)),
                )
            )
            status = CodingAgentPhase(str(data.get("status") or ("COMPLETE" if approved else "RETRY")).upper())
            reason = str(data.get("reason") or ("verified" if approved else "review rejected"))
            remaining_risks = tuple(str(item) for item in data.get("remaining_risks", data.get("risks", [])))
            next_action = str(data.get("next_action") or data.get("next") or "")
            review = CodingAgentReview(approved, status, reason, remaining_risks, next_action, payload[:1200])
            if (
                review.approved
                and self._operational_profile
                is OperationalProfile.MAXIMUM_QUALITY
            ):
                critic_payload = self._call_model(
                    self.prompts.critic_prompt(plan, observation, data)
                )
                critic = self._decode_json(critic_payload)
                if str(critic.get("decision", "")).upper() != "PASS":
                    review = CodingAgentReview(
                        False,
                        CodingAgentPhase.RETRY,
                        str(critic.get("reason") or "independent critic rejected result"),
                        tuple(
                            str(item)
                            for item in critic.get("missing_tests", ())
                        ),
                        "address critic findings",
                        critic_payload[:1200],
                    )
        except Exception as exc:
            review = CodingAgentReview(False, CodingAgentPhase.BLOCKED, str(exc), (type(exc).__name__,), "", str(exc))
        self.state.last_review = review.as_dict()
        self.state.phase = review.status
        self.state.next_action = review.next_action or review.reason
        self._save()
        self._last_review = review
        return review

    def run_cycle(
        self,
        objective: str | None = None,
        *,
        approval: bool = True,
    ) -> CodingAgentRunResult:
        if objective:
            self.start(objective, approval_required=approval)
        if not self.state.objective.strip():
            raise CodingAgentError("objective is required")
        if self.state.paused:
            return CodingAgentRunResult(self.task_id, CodingAgentPhase.PAUSED, self.state, None, None, None, "", "paused")
        if self.state.step_index >= self.state.max_steps:
            self.state.phase = CodingAgentPhase.BLOCKED
            self._save()
            return CodingAgentRunResult(self.task_id, CodingAgentPhase.BLOCKED, self.state, None, None, None, "", "step budget exhausted")
        analysis = self.analyze(self.state.objective)
        if not analysis.valid or analysis.plan is None:
            self.state.phase = CodingAgentPhase.BLOCKED
            self._save()
            return CodingAgentRunResult(self.task_id, CodingAgentPhase.BLOCKED, self.state, None, None, None, analysis.prompt_preview, analysis.reason)
        plan = analysis.plan
        self.persistence.save_plan(plan)
        self.state.last_plan = plan.as_dict()
        self.state.phase = CodingAgentPhase.ACT
        self._save()
        observation = self.act(plan, approval=approval)
        review = self.review(plan, observation)
        command_ok = observation.command_result is None or observation.command_result.exit_code in (0, None)
        tests_ok = all(
            test_result.get("exit_code") in (0, None)
            for test_result in self.state.tests[-len(observation.tests):]
        ) if observation.tests else True
        if review.approved and not observation.errors and command_ok and tests_ok:
            self.state.phase = CodingAgentPhase.COMPLETE
            summary = review.reason
            status = CodingAgentPhase.COMPLETE
        elif self.state.step_index >= self.state.retry_limit:
            self.state.phase = CodingAgentPhase.BLOCKED
            summary = review.reason
            status = CodingAgentPhase.BLOCKED
        else:
            self.state.phase = CodingAgentPhase.RETRY
            summary = review.reason
            status = CodingAgentPhase.RETRY
        self._save()
        return CodingAgentRunResult(
            self.task_id,
            status,
            self.state,
            plan,
            observation,
            review,
            analysis.prompt_preview,
            summary,
        )

    def run_until_complete(
        self,
        *,
        approval: bool = True,
        max_cycles: int | None = None,
    ) -> tuple[CodingAgentRunResult, ...]:
        outcomes: list[CodingAgentRunResult] = []
        limit = max_cycles if max_cycles is not None else self.state.max_steps
        for _ in range(max(1, limit)):
            outcome = self.run_cycle(approval=approval)
            outcomes.append(outcome)
            if outcome.status in {CodingAgentPhase.COMPLETE, CodingAgentPhase.BLOCKED}:
                break
        return tuple(outcomes)

    def pause(self) -> CodingAgentState:
        self.state.paused = True
        self.state.phase = CodingAgentPhase.PAUSED
        self._save()
        return self.state

    def resume(self) -> CodingAgentState:
        self.state.paused = False
        if self.state.phase is CodingAgentPhase.PAUSED:
            self.state.phase = CodingAgentPhase.ANALYZE
        self._save()
        return self.state

    def stop(self) -> CodingAgentState:
        self.state.paused = True
        self.state.phase = CodingAgentPhase.BLOCKED
        self._save()
        return self.state

    def rollback(self) -> CodingAgentState:
        backups = self.worker.load_backups()
        for backup in backups:
            encoded = backup.stem.rsplit("__", 1)[0]
            target = self.workspace / Path(*encoded.split("__"))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(backup.read_bytes())
        self.state.phase = CodingAgentPhase.RETRY
        self.state.errors.append("rollback applied")
        self._save()
        return self.state

    def status(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "phase": self.state.phase.value,
            "objective": self.state.objective,
            "workspace": self.state.workspace,
            "model": self.state.model,
            "step_index": self.state.step_index,
            "completed_steps": list(self.state.completed_steps),
            "modified_files": list(self.state.modified_files),
            "commands": list(self.state.commands),
            "diffs": list(self.state.diffs),
            "tests": list(self.state.tests),
            "errors": list(self.state.errors),
            "budget": {
                "max_steps": self.state.max_steps,
                "retry_limit": self.state.retry_limit,
                "budget_minutes": self.state.budget_minutes,
            },
            "last_plan": self.state.last_plan,
            "last_observation": self.state.last_observation,
            "last_review": self.state.last_review,
            "state_path": str(self.persistence.store.state_path),
        }

    def _save(self) -> None:
        self.persistence.save(self.state)
        self.persistence.append_history(
            {
                "task_id": self.task_id,
                "phase": self.state.phase.value,
                "step_index": self.state.step_index,
                "completed_steps": list(self.state.completed_steps),
                "modified_files": list(self.state.modified_files),
                "errors": list(self.state.errors),
                "updated_at": self.state.updated_at,
            }
        )
        self.persistence.append_audit(
            {
                "task_id": self.task_id,
                "phase": self.state.phase.value,
                "workspace": self.state.workspace,
                "objective": self.state.objective,
                "model": self.state.model,
                "modified_files": list(self.state.modified_files),
                "errors": list(self.state.errors),
            }
        )

    def _persist_active_task(self) -> None:
        active = self.state_dir / "active_task.json"
        active.write_text(
            json.dumps({"task_id": self.task_id, "workspace": str(self.workspace)}, indent=2, sort_keys=True),
            encoding="utf-8",
        )

    def _active_task_id(self) -> str | None:
        active = self.state_dir / "active_task.json"
        if not active.exists():
            return None
        try:
            data = json.loads(active.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        task_id = str(data.get("task_id", "")).strip()
        return task_id or None


def demo_agent_state(task_id: str, objective: str, workspace: Path, model: str = "gemma3:12b") -> CodingAgentState:
    return CodingAgentState(
        task_id=task_id,
        objective=objective,
        workspace=str(workspace),
        model=model,
    )
