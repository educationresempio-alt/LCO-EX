"""Safe agent authoring built on existing action-plan and policy contracts."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Protocol
from uuid import uuid4

from lco.ai.actions import ActionAuditLog, ActionExecutor, ActionRegistry, create_safe_registry
from lco.ai.policy import ActionPolicy, RiskLevel
from lco.ai.provider import ProviderUnavailableError
from lco.agents.runtime import AssistantIdentity, AssistantRuntime, MemoryKind
from lco.automation import (
    BrowserAction,
    BrowserActionType,
    BrowserPolicy,
    ChromeCdpWorker,
)
from lco.openclaw.capabilities import PublicWebClient


class AgentBuildError(ValueError):
    """A manifest, dependency, permission or lifecycle policy is invalid."""


class AgentStatus(StrEnum):
    DRAFT = "DRAFT"
    ANALYZED = "ANALYZED"
    APPROVED = "APPROVED"
    TESTED = "TESTED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class AgentStep:
    step_id: str
    action: str
    parameters: dict[str, str] = field(default_factory=dict)
    requires_confirmation: bool = False
    verification: str = "result status is successful"


@dataclass
class AgentManifest:
    agent_id: str
    name: str
    version: str
    objective: str
    mode: str
    system_prompt: str
    steps: list[AgentStep]
    capabilities: list[str] = field(default_factory=list)
    filesystem_paths: list[str] = field(default_factory=list)
    allowed_domains: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    confirmations: list[str] = field(default_factory=list)
    credentials: list[str] = field(default_factory=list)
    timeout_seconds: float = 30.0
    retry_limit: int = 0
    stop_condition: str = "success, error, cancellation or budget exhausted"
    success_condition: str = "all steps verified"
    failure_condition: str = "a required step fails verification"
    audit: bool = True
    rollback: bool = True
    status: AgentStatus = AgentStatus.DRAFT
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def validate(self, registry: ActionRegistry) -> "AgentManifest":
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{2,63}", self.agent_id):
            raise AgentBuildError("agent_id must be a stable lowercase slug")
        if not self.name.strip() or not self.objective.strip():
            raise AgentBuildError("name and objective are required")
        if self.mode not in {"local", "browser", "api"}:
            raise AgentBuildError("unsupported agent mode")
        if not 1 <= len(self.steps) <= 20 or self.timeout_seconds <= 0 or self.retry_limit < 0:
            raise AgentBuildError("invalid steps, timeout or retry limit")
        for step in self.steps:
            if step.action not in registry.handlers:
                raise AgentBuildError(f"action is not allowlisted: {step.action}")
            if step.action in {"create_folder", "open_data_folder"}:
                registry.validate_path(step.parameters.get("path", ""))
        if self.mode == "browser" and not self.allowed_domains:
            raise AgentBuildError("browser agents require an explicit domain allowlist")
        if any(Path(path).drive.casefold() == "c:" and "windows" in path.casefold() for path in self.filesystem_paths):
            raise AgentBuildError("Windows system paths are forbidden")
        return self

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["status"] = self.status.value
        return value


@dataclass(frozen=True)
class AgentAnalysis:
    valid: bool
    reason: str
    manifest: AgentManifest | None = None
    provider: str = "local-policy"
    fallback: bool = False
    risks: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentRunResult:
    agent_id: str
    success: bool
    status: str
    step_results: tuple[str, ...]
    error: str = ""


class _StructuredProvider(Protocol):
    def generate_structured(self, prompt: str) -> str: ...


class AgentCatalog:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def paths(self) -> list[Path]:
        return sorted(self.root.glob("*/manifest.json"))

    def load(self, agent_id: str) -> AgentManifest:
        path = self.root / agent_id / "manifest.json"
        if not path.is_file():
            raise AgentBuildError(f"agent not found: {agent_id}")
        raw = json.loads(path.read_text(encoding="utf-8"))
        if raw.get("schema") != "lco.agent.v1":
            raise AgentBuildError("unsupported agent manifest schema")
        payload = raw["manifest"]
        steps = [AgentStep(**step) for step in payload.pop("steps", [])]
        return AgentManifest(**{**payload, "steps": steps, "status": AgentStatus(payload.get("status", "DRAFT"))})

    def list(self) -> list[AgentManifest]:
        return [self.load(path.parent.name) for path in self.paths()]

    def save(self, manifest: AgentManifest) -> Path:
        target = self.root / manifest.agent_id
        target.mkdir(parents=True, exist_ok=True)
        current = target / "manifest.json"
        if current.is_file():
            versions = target / "versions"
            versions.mkdir(exist_ok=True)
            old = json.loads(current.read_text(encoding="utf-8"))["manifest"]
            (versions / f"{old.get('version', 'previous')}.json").write_text(json.dumps(old, indent=2, sort_keys=True), encoding="utf-8")
        (target / "manifest.json").write_text(json.dumps({"schema": "lco.agent.v1", "manifest": manifest.as_dict()}, indent=2, sort_keys=True), encoding="utf-8")
        (target / "system_prompt.md").write_text(manifest.system_prompt + "\n", encoding="utf-8")
        (target / "workflow.json").write_text(json.dumps({"steps": [asdict(step) for step in manifest.steps]}, indent=2, sort_keys=True), encoding="utf-8")
        with (target / "audit.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": datetime.now(UTC).isoformat(), "status": manifest.status.value}, sort_keys=True) + "\n")
        return target

    def rollback(self, agent_id: str) -> AgentManifest:
        target = self.root / agent_id
        current_path = target / "manifest.json"
        if not current_path.is_file():
            raise AgentBuildError("agent not found")
        current_raw = json.loads(current_path.read_text(encoding="utf-8"))
        current_version = str(current_raw.get("manifest", {}).get("version", ""))
        versions = [
            path
            for path in (target / "versions").glob("*.json")
            if path.stem != current_version
        ]
        versions.sort(
            key=lambda path: (
                tuple(int(part) if part.isdigit() else -1 for part in path.stem.split(".")),
                path.stat().st_mtime_ns,
            ),
            reverse=True,
        )
        if not versions:
            raise AgentBuildError("no previous agent version is available")
        raw = json.loads(versions[0].read_text(encoding="utf-8"))
        manifest = AgentManifest(**{**raw, "steps": [AgentStep(**step) for step in raw.get("steps", [])], "status": AgentStatus.DISABLED})
        self.save(manifest)
        return manifest


class AgentBuilder:
    """Analyze, approve, persist and test agents without implicit execution."""
    def __init__(self, root: Path, workspace: Path, provider: _StructuredProvider | None = None) -> None:
        self.catalog = AgentCatalog(root)
        self.runtime_root = root / ".assistant-runtime"
        self.workspace = workspace.resolve()
        self.registry = create_safe_registry(self.workspace)
        self.provider = provider
        self._browser_worker: ChromeCdpWorker | None = None
        self._browser_domains: tuple[str, ...] = ()

    def _ensure_browser_handler(self, domains: tuple[str, ...]) -> None:
        if "open_public_url" not in self.registry.handlers:
            def open_public_url(parameters: dict[str, str]) -> str:
                result = PublicWebClient(allowed_domains=domains).fetch(
                    parameters.get("url", "")
                )
                return json.dumps(
                    {
                        "title": result.get("title", ""),
                        "chars": len(str(result.get("text", ""))),
                    },
                    sort_keys=True,
                )

            self.registry.register("open_public_url", open_public_url)
        if domains and (
            self._browser_worker is None or self._browser_domains != domains
        ):
            if self._browser_worker is not None:
                self._browser_worker.stop()
            self._browser_worker = ChromeCdpWorker(
                BrowserPolicy(
                    domains,
                    self.catalog.root / ".browser",
                    self.catalog.root / ".browser-downloads",
                    visible=True,
                )
            )
            self._browser_domains = domains

        def execute_browser(
            action: BrowserActionType, parameters: dict[str, str]
        ) -> str:
            if self._browser_worker is None:
                raise AgentBuildError("browser worker is not configured")
            result = self._browser_worker.execute(
                BrowserAction(
                    action,
                    url=parameters.get("url", ""),
                    selector=parameters.get("selector", ""),
                    value=parameters.get("value", ""),
                    query=parameters.get("query", ""),
                )
            )
            if result.status != "PASS":
                raise AgentBuildError(result.error)
            return json.dumps(result.as_dict(), sort_keys=True)

        handlers = {
            "browser_open": BrowserActionType.OPEN,
            "browser_search": BrowserActionType.SEARCH,
            "browser_screenshot": BrowserActionType.SCREENSHOT,
            "browser_download": BrowserActionType.DOWNLOAD,
        }
        def make_handler(
            browser_action: BrowserActionType,
        ) -> Callable[[dict[str, str]], str]:
            def handler(parameters: dict[str, str]) -> str:
                return execute_browser(browser_action, parameters)

            return handler

        for name, action in handlers.items():
            if name not in self.registry.handlers:
                self.registry.register(name, make_handler(action))

    def analyze(self, name: str, objective: str, *, mode: str = "local", folders: tuple[str, ...] = (), domains: tuple[str, ...] = (), max_steps: int = 3, confirmations: tuple[str, ...] = (), stop_condition: str = "success, error, cancellation or budget exhausted", actions: tuple[str, ...] = ()) -> AgentAnalysis:
        if not name.strip() or not objective.strip():
            return AgentAnalysis(False, "name and objective are required")
        if mode == "browser":
            self._ensure_browser_handler(domains)
        allowed = "show_status, run_diagnostics, export_report, create_folder, open_data_folder"
        if mode == "browser":
            allowed += (
                ", open_public_url, browser_open, browser_search, "
                "browser_screenshot, browser_download"
            )
        prompt = ("Return only JSON for an lco.agent.v1 manifest. Do not invent actions. "
                  f"Allowed actions: {allowed}. "
                  f"Name={name}; objective={objective}; mode={mode}; folders={folders}; domains={domains}; max_steps={max_steps}.")
        raw: dict[str, Any] | None = None
        provider_name, fallback = "local-policy", True
        if self.provider is not None:
            try:
                text = self.provider.generate_structured(prompt)
                candidate = json.loads(text)
                if isinstance(candidate, dict):
                    raw = candidate
                    provider_name, fallback = "ollama", False
            except (ProviderUnavailableError, ValueError, json.JSONDecodeError):
                pass
        steps_raw = raw.get("steps", []) if raw else []
        if not steps_raw and actions:
            steps_raw = [{"step_id": f"step-{index}", "action": action, "parameters": {}} for index, action in enumerate(actions[:max_steps], 1)]
        if not isinstance(steps_raw, list) or not steps_raw:
            steps_raw = [{"step_id": "step-1", "action": "show_status", "parameters": {}, "requires_confirmation": False}]
        steps = [AgentStep(str(item.get("step_id", f"step-{index}")), str(item.get("action", "show_status")), {str(k): str(v) for k, v in dict(item.get("parameters", {})).items()}, bool(item.get("requires_confirmation", False))) for index, item in enumerate(steps_raw[:max_steps], 1)]
        manifest = AgentManifest(self._slug(name), name.strip(), "1.0.0", objective.strip(), mode, "You are a bounded LCO assistant. Never bypass policy or approval.", steps, [step.action for step in steps], list(folders), list(domains), [], list(confirmations), [], 30.0, 0, stop_condition)
        try:
            manifest.validate(self.registry)
        except AgentBuildError as exc:
            return AgentAnalysis(False, str(exc), None, provider_name, fallback)
        risks = tuple("explicit confirmation required" for step in steps if step.requires_confirmation)
        return AgentAnalysis(True, "validated", manifest, provider_name, fallback, risks)

    def approve(self, manifest: AgentManifest) -> AgentManifest:
        if manifest.mode == "browser":
            self._ensure_browser_handler(tuple(manifest.allowed_domains))
        manifest.validate(self.registry).status = AgentStatus.APPROVED
        self.catalog.save(manifest)
        runtime = AssistantRuntime.open(
            self.runtime_root,
            AssistantIdentity(manifest.agent_id, manifest.name, manifest.objective, manifest.version),
        )
        runtime.memory.add(
            MemoryKind.CAPABILITY,
            {"capabilities": list(manifest.capabilities), "tools": [step.action for step in manifest.steps]},
            origin="agent_builder_approval",
            reliability=1.0,
        )
        return manifest

    def build(self, manifest: AgentManifest) -> Path:
        if manifest.mode == "browser":
            self._ensure_browser_handler(tuple(manifest.allowed_domains))
        if manifest.status is not AgentStatus.APPROVED:
            raise AgentBuildError("explicit approval is required before generation")
        manifest.validate(self.registry)
        manifest.status = AgentStatus.TESTED
        return self.catalog.save(manifest)

    def test(self, agent_id: str) -> AgentManifest:
        manifest = self.catalog.load(agent_id)
        if manifest.mode == "browser":
            self._ensure_browser_handler(tuple(manifest.allowed_domains))
        manifest.validate(self.registry)
        manifest.status = AgentStatus.TESTED
        self.catalog.save(manifest)
        return manifest

    def set_status(self, agent_id: str, status: AgentStatus) -> AgentManifest:
        manifest = self.catalog.load(agent_id)
        if manifest.mode == "browser":
            self._ensure_browser_handler(tuple(manifest.allowed_domains))
        if status is AgentStatus.ENABLED and manifest.status not in {AgentStatus.TESTED, AgentStatus.DISABLED}:
            raise AgentBuildError("agent must pass test before start")
        manifest.status = status
        self.catalog.save(manifest)
        return manifest

    def run(self, agent_id: str, *, consent: bool = False) -> AgentRunResult:
        """Run only an enabled, validated manifest through the existing action broker."""
        manifest = self.catalog.load(agent_id)
        if manifest.mode == "browser":
            self._ensure_browser_handler(tuple(manifest.allowed_domains))
        manifest.validate(self.registry)
        if manifest.status is not AgentStatus.ENABLED:
            raise AgentBuildError("agent must be enabled before start")
        if not consent:
            raise AgentBuildError("explicit start consent is required")
        rules = {"create_folder": RiskLevel.MEDIUM, "open_data_folder": RiskLevel.LOW, "run_diagnostics": RiskLevel.LOW, "show_status": RiskLevel.LOW, "export_report": RiskLevel.MEDIUM}
        if manifest.mode == "browser":
            rules["open_public_url"] = RiskLevel.LOW
            rules.update(
                {
                    "browser_open": RiskLevel.LOW,
                    "browser_search": RiskLevel.LOW,
                    "browser_screenshot": RiskLevel.LOW,
                    "browser_download": RiskLevel.LOW,
                }
            )
        executor = ActionExecutor(self.registry, ActionAuditLog(), ActionPolicy(rules))
        runtime = AssistantRuntime.open(
            self.runtime_root,
            AssistantIdentity(manifest.agent_id, manifest.name, manifest.objective, manifest.version),
        )
        results: list[str] = []
        try:
            for step in manifest.steps:
                proposal = self.registry.propose(
                    step.action,
                    step.parameters,
                    f"agent {manifest.agent_id}: {step.step_id}",
                )
                approved = executor.approve(
                    proposal, confirmations=2 if step.requires_confirmation else 1
                )
                completed, result = executor.execute(approved)
                results.append(result)
                if completed.state.value != "EXECUTED":
                    runtime.memory.add(
                        MemoryKind.ERROR,
                        {"step_id": step.step_id, "error": result},
                        origin="agent_run",
                        reliability=1.0,
                    )
                    return AgentRunResult(
                        agent_id, False, "FAILED", tuple(results), result
                    )
            runtime.memory.add(
                MemoryKind.PROCEDURAL,
                {"steps": [step.step_id for step in manifest.steps], "verified": True},
                origin="agent_run",
                reliability=0.9,
            )
            runtime.reflection.reflect(
                task_id=agent_id,
                skill_id="",
                worked=("workflow eseguito", "risultati acquisiti"),
                failed=(),
                improvements=(),
            )
            return AgentRunResult(agent_id, True, "COMPLETED", tuple(results))
        finally:
            if self._browser_worker is not None:
                self._browser_worker.stop()
                self._browser_worker = None

    @staticmethod
    def _slug(name: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", name.casefold()).strip("-")
        return slug[:60] or f"agent-{uuid4().hex[:8]}"
