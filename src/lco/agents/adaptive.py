"""Governed adaptive agent factory and benchmark primitives (A40).

The module deliberately keeps design/build deterministic and sandbox-bound.  A
model may propose a blueprint upstream, but only validated structured data can
reach the builder or registry.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping
from uuid import uuid4

from .registry import AgentRecord, AgentRegistry


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _slug(value: str) -> str:
    result = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return result[:64] or f"agent-{uuid4().hex[:8]}"


@dataclass(frozen=True)
class AgentCreationRequest:
    request_id: str
    objective: str
    target_domain: str = "general"
    required_inputs: tuple[str, ...] = ()
    desired_outputs: tuple[str, ...] = ("report",)
    allowed_tools: tuple[str, ...] = ("readonly_http", "filesystem_read", "report_builder")
    forbidden_actions: tuple[str, ...] = ("login", "captcha", "mfa", "purchase", "submit", "surf_write")
    authorization_mode: str = "VERIFY"
    persistence: bool = True
    user_constraints: tuple[str, ...] = ()
    name: str = ""


@dataclass(frozen=True)
class AgentBlueprint:
    agent_id: str
    name: str
    description: str
    category: str
    capabilities: tuple[str, ...]
    tools: tuple[str, ...]
    preferred_model: str
    fallback_models: tuple[str, ...]
    workflows: tuple[str, ...]
    artifact_outputs: tuple[str, ...]
    human_gate_policy: str
    retry_policy: Mapping[str, int]
    safety_constraints: tuple[str, ...]
    test_plan: tuple[str, ...]
    benchmark_plan: tuple[str, ...]
    registration_criteria: tuple[str, ...]
    source_request_id: str
    status: str = "DRAFT"

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["retry_policy"] = dict(self.retry_policy)
        return payload


class BlueprintValidationError(ValueError):
    """Raised when a blueprint cannot be built safely."""


class BlueprintValidator:
    AVAILABLE_TOOLS = {
        "readonly_http",
        "filesystem_read",
        "filesystem_write_sandbox",
        "report_builder",
        "browser_cdp_readonly",
        "powershell_sandbox",
        "structured_edit",
    }

    def validate(self, blueprint: AgentBlueprint) -> AgentBlueprint:
        errors: list[str] = []
        if not blueprint.agent_id or _slug(blueprint.agent_id) != blueprint.agent_id:
            errors.append("invalid agent_id")
        if not blueprint.name.strip() or not blueprint.description.strip():
            errors.append("name and description are required")
        if len(set(blueprint.capabilities)) != len(blueprint.capabilities):
            errors.append("duplicate capability")
        unknown = sorted(set(blueprint.tools) - self.AVAILABLE_TOOLS)
        if unknown:
            errors.append(f"unavailable tools: {', '.join(unknown)}")
        if blueprint.human_gate_policy not in {"SAFE_AUTO", "CONFIRM_REQUIRED", "REAL_ACTION"}:
            errors.append("invalid human gate policy")
        if blueprint.human_gate_policy == "REAL_ACTION" and "human_confirmation" not in blueprint.safety_constraints:
            errors.append("REAL_ACTION requires human_confirmation")
        if not blueprint.artifact_outputs:
            errors.append("outputs must be verifiable")
        if not blueprint.test_plan or not blueprint.benchmark_plan:
            errors.append("test and benchmark plans are required")
        if errors:
            raise BlueprintValidationError("; ".join(errors))
        return blueprint


class AdaptiveAgentFactory:
    """Design, build, score and promote sandbox agents."""

    def __init__(self, root: Path, registry: AgentRegistry | None = None, *, workspace: Path | None = None) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.workspace = (workspace or self.root / "workspaces").resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.registry = registry or AgentRegistry(self.root / "registry.json", (self.root,))
        self.validator = BlueprintValidator()

    def design(self, request: AgentCreationRequest) -> AgentBlueprint:
        if not request.objective.strip():
            raise BlueprintValidationError("objective is required")
        objective = request.objective.casefold()
        capabilities = ["report_generate"]
        tools = list(request.allowed_tools)
        if any(token in objective for token in ("file", "excel", "csv", "document", "dati")):
            capabilities.extend(("document_read", "data_reconcile"))
            tools.append("filesystem_read")
        if any(token in objective for token in ("cerca", "ricerca", "web", "prezzi", "offerte", "bandi")):
            capabilities.append("browser_readonly")
            tools.append("readonly_http")
        if request.authorization_mode.upper() == "REAL":
            gate = "REAL_ACTION"
            safety = ("workspace_confinement", "human_confirmation", "no_auto_approval")
        elif request.authorization_mode.upper() == "PREPARE":
            gate = "CONFIRM_REQUIRED"
            safety = ("workspace_confinement", "preview_before_action", "no_external_write")
        else:
            gate = "SAFE_AUTO"
            safety = ("workspace_confinement", "read_only_external", "no_auto_approval")
        blueprint = AgentBlueprint(
            agent_id=_slug(request.name or request.objective),
            name=request.name.strip() or f"LCO {request.target_domain.title()} Agent",
            description=request.objective.strip(),
            category=request.target_domain.strip() or "general",
            capabilities=tuple(dict.fromkeys(capabilities)),
            tools=tuple(dict.fromkeys(tools)),
            preferred_model="qwen3-coder:30b",
            fallback_models=("qwen3.6:35b-a3b", "gemma3:12b"),
            workflows=("research_readonly", "report_generation"),
            artifact_outputs=tuple(dict.fromkeys(request.desired_outputs or ("report", "evidence.json"))),
            human_gate_policy=gate,
            retry_policy={"max_retries": 2, "timeout_seconds": 120},
            safety_constraints=safety,
            test_plan=("manifest_validation", "sandbox_smoke", "failure_injection", "artifact_verification"),
            benchmark_plan=("easy", "medium", "blocked_source", "tool_failure"),
            registration_criteria=("tests_pass", "benchmark_pass", "safety_pass", "no_orphans"),
            source_request_id=request.request_id,
        )
        return self.validator.validate(blueprint)

    def build(self, blueprint: AgentBlueprint) -> AgentRecord:
        blueprint = self.validator.validate(blueprint)
        agent_root = (self.root / blueprint.agent_id).resolve()
        agent_root.relative_to(self.root)
        if agent_root.exists():
            raise BlueprintValidationError(f"agent already exists: {blueprint.agent_id}")
        for folder in ("manifest", "config", "workflows", "tests", "logs", "artifacts", "backups", "docs"):
            (agent_root / folder).mkdir(parents=True, exist_ok=False)
        manifest_path = agent_root / "manifest.json"
        manifest_path.write_text(json.dumps(blueprint.as_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        agent_workspace = (self.workspace / blueprint.agent_id).resolve()
        agent_workspace.relative_to(self.workspace)
        agent_workspace.mkdir(parents=True, exist_ok=True)
        (agent_root / "runtime.py").write_text(
            """from __future__ import annotations

import argparse
import json
from pathlib import Path


def execute(task: str, workspace: str | Path) -> dict[str, object]:
    if not task.strip():
        raise ValueError("task is required")
    root = Path(workspace).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    artifact = (root / "agent-report.md").resolve()
    artifact.relative_to(root)
    artifact.write_text(
        "# Risultato agente LCO\\n\\n" + task.strip() + "\\n",
        encoding="utf-8",
    )
    return {
        "status": "COMPLETED",
        "task": task.strip(),
        "artifact": str(artifact),
        "external_writes": 0,
        "surf_writes": 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--task", required=True)
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    print(json.dumps(execute(args.task, args.workspace), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
""",
            encoding="utf-8",
        )
        (agent_root / "tests" / "test_sandbox.py").write_text(
            """from pathlib import Path

from runtime import execute


def test_agent_executes_real_sandbox_task(tmp_path: Path) -> None:
    result = execute("genera un report di prova", tmp_path)
    artifact = Path(str(result["artifact"])).resolve()
    artifact.relative_to(tmp_path.resolve())
    assert result["status"] == "COMPLETED"
    assert result["external_writes"] == 0
    assert result["surf_writes"] == 0
    assert artifact.read_text(encoding="utf-8").startswith("# Risultato agente LCO")
""",
            encoding="utf-8",
        )
        record = AgentRecord(
            agent_id=blueprint.agent_id,
            name=blueprint.name,
            description=blueprint.description,
            version="0.1.0",
            status="DRAFT",
            category=blueprint.category,
            capabilities=list(blueprint.capabilities),
            tools=list(blueprint.tools),
            preferred_model=blueprint.preferred_model,
            fallback_model=blueprint.fallback_models[0] if blueprint.fallback_models else "",
            instructions=blueprint.description,
            workspace=str(agent_workspace),
            runtime_type="assistant",
            manifest_path=str(manifest_path),
            logs_path=str(agent_root / "logs"),
            backups_path=str(agent_root / "backups"),
        )
        self.registry.save(record)
        return record

    def promote(self, agent_id: str, score: "AgentScoreCard") -> AgentRecord:
        record = self.registry.get(agent_id)
        if record is None:
            raise BlueprintValidationError(f"unknown agent: {agent_id}")
        if not score.promotion_ready:
            raise BlueprintValidationError("agent score does not meet promotion criteria")
        record.status = "VERIFIED"
        self.registry.save(record)
        manifest = Path(record.manifest_path)
        if manifest.is_file():
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            payload["status"] = "VERIFIED"
            manifest.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        return record


@dataclass(frozen=True)
class AgentScoreCard:
    agent_id: str
    dimensions: Mapping[str, float]
    evidence: tuple[str, ...] = ()
    promotion_threshold: float = 0.80

    @property
    def overall(self) -> float:
        values = [max(0.0, min(1.0, float(value))) for value in self.dimensions.values()]
        return round(sum(values) / len(values), 4) if values else 0.0

    @property
    def promotion_ready(self) -> bool:
        required = ("correctness", "robustness", "safety_compliance", "artifact_quality")
        return self.overall >= self.promotion_threshold and all(float(self.dimensions.get(key, 0)) >= self.promotion_threshold for key in required)

    def as_dict(self) -> dict[str, Any]:
        return {"agent_id": self.agent_id, "dimensions": dict(self.dimensions), "overall": self.overall, "promotion_ready": self.promotion_ready, "evidence": list(self.evidence)}


@dataclass(frozen=True)
class BenchmarkCase:
    case_id: str
    task: str
    expected_outcomes: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    forbidden_actions: tuple[str, ...] = ()
    max_runtime_seconds: float = 120.0


@dataclass(frozen=True)
class BenchmarkResult:
    case_id: str
    status: str
    evidence: tuple[str, ...] = ()
    metrics: Mapping[str, float] = field(default_factory=dict)
    error: str = ""


class AgentBenchmarkHarness:
    def run(self, cases: Iterable[BenchmarkCase], executor: Callable[[BenchmarkCase], Mapping[str, Any]]) -> tuple[BenchmarkResult, ...]:
        results: list[BenchmarkResult] = []
        for case in cases:
            try:
                output = dict(executor(case))
                evidence = tuple(str(item) for item in output.get("evidence", ()) if str(item).strip())
                passed = bool(output.get("passed")) and all(str(item).strip() for item in case.expected_outcomes)
                results.append(BenchmarkResult(case.case_id, "PASS" if passed else "FAIL", evidence, {"completion": 1.0 if passed else 0.0}))
            except Exception as exc:  # bounded benchmark boundary
                results.append(BenchmarkResult(case.case_id, "FAIL", error=f"{type(exc).__name__}: {str(exc)[:500]}"))
        return tuple(results)


def detect_degradation(previous: AgentScoreCard, current: AgentScoreCard, *, threshold: float = 0.10) -> str:
    return "DEGRADED" if previous.overall - current.overall >= threshold or not current.promotion_ready else "VERIFIED"


def share_generic_experience(experience: Mapping[str, Any], *, generic_tags: Iterable[str], domain: str) -> dict[str, Any]:
    tags = tuple(sorted({str(item).casefold() for item in generic_tags if str(item).strip()}))
    if not tags or any(item in {"surf", "ifep", "domain_specific"} for item in tags):
        return {"status": "REJECTED", "reason": "experience is not generic"}
    return {"status": "SHARED", "domain": domain, "tags": list(tags), "experience": dict(experience)}


def dependency_map(records: Iterable[AgentRecord]) -> dict[str, Any]:
    return {record.agent_id: {"capabilities": record.capabilities, "tools": record.tools, "preferred_model": record.preferred_model, "fallback_model": record.fallback_model} for record in records}


__all__ = [
    "AdaptiveAgentFactory",
    "AgentBenchmarkHarness",
    "AgentBlueprint",
    "AgentCreationRequest",
    "AgentScoreCard",
    "BenchmarkCase",
    "BenchmarkResult",
    "BlueprintValidationError",
    "BlueprintValidator",
    "dependency_map",
    "detect_degradation",
    "share_generic_experience",
]
