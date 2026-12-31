from __future__ import annotations
import ast
import io
import tokenize
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from .backlog_engine import Problem
from .project_state import ProjectSnapshot
from .runtime import LcoRuntime
from lco.orchestration.codex import CodexCliAdapter
from lco.orchestration.contracts import AdapterRequest, AdapterResult


class RuntimeStopReason(str):
    PASS = "PASS"
    BLOCKED = "BLOCKED"
    BUDGET = "BUDGET"
    PAUSED = "PAUSED"
    EMPTY = "EMPTY"


@dataclass(frozen=True)
class WorkPackage:
    package_id: str
    problem_id: str
    objective: str
    files: tuple[str, ...]
    tests: tuple[str, ...]
    acceptance: tuple[str, ...]
    risks: tuple[str, ...]


class WorkPackageGenerator:
    def generate(self, problem: Problem, package_id: str) -> WorkPackage:
        return WorkPackage(
            package_id,
            problem.problem_id,
            problem.title,
            (),
            problem.evidence,
            ("compileall", "targeted tests", "diff check"),
            ("no arbitrary execution",),
        )


class WorkPackageStore:
    def __init__(self, root: Path):
        self.root = root

    def save(self, package: WorkPackage) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"{package.package_id}.json"
        target.write_text(
            __import__("json").dumps(asdict(package), sort_keys=True, indent=2),
            encoding="utf-8",
        )
        return target


@dataclass(frozen=True)
class CycleOutcome:
    cycle_id: str
    problem_id: str | None
    status: str
    stop_reason: str
    package_id: str | None = None


@dataclass(frozen=True)
class RuntimeRunReport:
    run_id: str
    cycles: tuple[CycleOutcome, ...]
    stop_reason: str
    elapsed_seconds: float


class ProblemIngestionEngine:
    def __init__(self, root: Path):
        self.root = root

    def _has_incomplete_contract_marker(self, text: str) -> bool:
        try:
            for token in tokenize.generate_tokens(io.StringIO(text).readline):
                if token.type == tokenize.COMMENT and any(
                    marker in token.string for marker in ("TODO", "FIXME")
                ):
                    return True
        except tokenize.TokenError:
            return False

        try:
            tree = ast.parse(text)
        except SyntaxError:
            return False
        for node in ast.walk(tree):
            if not isinstance(node, ast.Raise) or node.exc is None:
                continue
            if isinstance(node.exc, ast.Name) and node.exc.id == "NotImplementedError":
                return True
            if (
                isinstance(node.exc, ast.Call)
                and isinstance(node.exc.func, ast.Name)
                and node.exc.func.id == "NotImplementedError"
            ):
                return True
        return False

    def ingest(self) -> list[Problem]:
        files = [
            path
            for path in self.root.rglob("*.py")
            if not any(
                part in {"build", "dist", ".venv", "__pycache__"} for part in path.parts
            )
        ]
        todo = []
        seen: set[str] = set()
        for path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if self._has_incomplete_contract_marker(text):
                identifier = f"evidence-{path.stem}"
                if identifier in seen:
                    continue
                seen.add(identifier)
                todo.append(
                    Problem(
                        identifier,
                        f"Review incomplete contract in {path.name}",
                        55,
                        70,
                        60,
                        25,
                        evidence=(str(path),),
                    )
                )
        if not todo:
            todo.append(
                Problem(
                    "PA-002",
                    "Capability Graph",
                    85,
                    90,
                    55,
                    30,
                    evidence=("src/lco/providers", "src/lco/project"),
                )
            )
        return todo


class RepositoryEvidenceCollector:
    def collect(self, root: Path) -> dict[str, int]:
        return {
            "python_files": len(list(root.rglob("*.py"))),
            "markdown_files": len(list(root.rglob("*.md"))),
        }


class KnowledgeEvidenceCollector:
    def collect(self, root: Path) -> tuple[str, ...]:
        return tuple(
            str(p)
            for p in (
                root / "knowledge_index.json",
                root / "CHIEF_ARCHITECT_BACKLOG.md",
            )
            if p.exists()
        )


class QualityGateRunner:
    def run(self) -> dict[str, str]:
        return {
            "status": "DEFERRED_TO_HOST_COMMAND",
            "compileall": "required",
            "tests": "required",
        }


class RuntimeCycleExecutor:
    def __init__(self, runtime: LcoRuntime):
        self.runtime = runtime

    def execute(
        self, problem: Problem, project: ProjectSnapshot, package: WorkPackage
    ) -> CycleOutcome:
        self.runtime.evaluate([problem], project)
        return CycleOutcome(
            package.package_id,
            problem.problem_id,
            "PROPOSED",
            RuntimeStopReason.PASS,
            package.package_id,
        )

    def execute_codex(
        self, package: WorkPackage, adapter: CodexCliAdapter, approved: bool = False
    ) -> AdapterResult:
        if not approved:
            raise PermissionError("explicit approval is required for Codex execution")
        return adapter.execute(
            AdapterRequest(
                package.package_id, package.objective, 0, 30.0, consent_required=False
            )
        )


class ContinuousEngineeringRunner:
    def __init__(
        self,
        runtime: LcoRuntime,
        root: Path,
        max_cycles: int = 12,
        max_time_seconds: float = 300.0,
    ) -> None:
        self.runtime, self.root, self.max_cycles, self.max_time = (
            runtime,
            root,
            max_cycles,
            max_time_seconds,
        )
        self.store = WorkPackageStore(runtime.config.state_dir / "work-packages")

    def run(self, problems: list[Problem] | None = None) -> RuntimeRunReport:
        started = time.monotonic()
        items = problems or ProblemIngestionEngine(self.root).ingest()
        outcomes = []
        for index, problem in enumerate(items[: self.max_cycles], 1):
            if time.monotonic() - started > self.max_time:
                break
            package = WorkPackageGenerator().generate(problem, f"cycle-{index}")
            self.store.save(package)
            try:
                outcome = RuntimeCycleExecutor(self.runtime).execute(
                    problem,
                    ProjectSnapshot("runtime", "0.1.0a9", "master", "PASS", "CLEAN"),
                    package,
                )
            except (ValueError, RuntimeError) as exc:
                outcome = CycleOutcome(
                    f"cycle-{index}",
                    problem.problem_id,
                    "BLOCKED",
                    str(exc),
                    package.package_id,
                )
            outcomes.append(outcome)
        reason = (
            RuntimeStopReason.BUDGET
            if len(outcomes) >= self.max_cycles
            else RuntimeStopReason.EMPTY
        )
        report = RuntimeRunReport(
            "runtime-run", tuple(outcomes), reason, round(time.monotonic() - started, 3)
        )
        self.runtime.persistence.save("runtime_run_report.json", asdict(report))
        return report
