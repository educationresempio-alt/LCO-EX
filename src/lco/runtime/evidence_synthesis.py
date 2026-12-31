from __future__ import annotations

import hashlib
import ast
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from .backlog_engine import Problem


@dataclass(frozen=True)
class ProblemEvidence:
    path: str
    detail: str
    line: int | None = None


@dataclass(frozen=True)
class ProblemCandidate:
    problem_id: str
    title: str
    description: str
    evidence: tuple[ProblemEvidence, ...]
    origin: str
    requirement: str | None
    acceptance: tuple[str, ...]
    status: str
    fingerprint: str
    product_value: float = 55
    architecture_value: float = 70
    technical_debt: float = 60
    risk: float = 25
    dependencies: tuple[str, ...] = ()

    def as_problem(self) -> Problem:
        return Problem(
            self.problem_id,
            self.title,
            self.product_value,
            self.architecture_value,
            self.technical_debt,
            self.risk,
            self.dependencies,
            evidence=tuple(item.path for item in self.evidence),
            status=self.status,
        )


@dataclass(frozen=True)
class ProblemValidationResult:
    valid: bool
    status: str
    reasons: tuple[str, ...] = ()


class EvidenceFingerprint:
    @staticmethod
    def create(origin: str, paths: tuple[str, ...], detail: str) -> str:
        value = "|".join((origin, detail, *sorted(paths)))
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


class ProblemDeduplicator:
    def deduplicate(self, candidates: list[ProblemCandidate]) -> list[ProblemCandidate]:
        seen: set[str] = set()
        result = []
        for candidate in candidates:
            if candidate.fingerprint not in seen:
                seen.add(candidate.fingerprint)
                result.append(candidate)
        return result


class ProblemReadinessEvaluator:
    def evaluate(
        self, candidate: ProblemCandidate, root: Path
    ) -> ProblemValidationResult:
        reasons: list[str] = []
        if not candidate.evidence:
            reasons.append("no evidence")
        if not candidate.acceptance:
            reasons.append("no acceptance criterion")
        if any(
            not (root / item.path).exists() and not Path(item.path).exists()
            for item in candidate.evidence
        ):
            reasons.append("evidence path missing")
        return ProblemValidationResult(
            not reasons, "READY" if not reasons else "BLOCKED", tuple(reasons)
        )


class EvidenceProblemSynthesizer:
    def synthesize(self, root: Path, problems: list[Problem]) -> list[ProblemCandidate]:
        candidates: list[ProblemCandidate] = []
        for problem in problems:
            paths = tuple(problem.evidence)
            evidence = tuple(
                ProblemEvidence(path, "ingestion evidence") for path in paths
            )
            fingerprint = EvidenceFingerprint.create(
                problem.problem_id, paths, problem.title
            )
            candidates.append(
                ProblemCandidate(
                    problem.problem_id,
                    problem.title,
                    problem.title,
                    evidence,
                    "repository",
                    None,
                    ("targeted tests pass", "compileall passes"),
                    problem.status,
                    fingerprint,
                    problem.product_value,
                    problem.architecture_value,
                    problem.technical_debt,
                    problem.risk,
                    problem.dependencies,
                )
            )
        return candidates


class ProblemLifecycleStore:
    def __init__(self, path: Path):
        self.path = path

    def save(self, candidates: list[ProblemCandidate]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps([asdict(item) for item in candidates], sort_keys=True, indent=2),
            encoding="utf-8",
        )

    def load(self) -> list[dict]:
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding="utf-8"))


class BacklogRefreshEngine:
    def __init__(self, root: Path):
        self.root = root
        self.store = ProblemLifecycleStore(
            root / ".lco-state" / "supervisor" / "problems.json"
        )

    def refresh(self) -> list[ProblemCandidate]:
        from .continuous_runner import ProblemIngestionEngine

        candidates = EvidenceProblemSynthesizer().synthesize(
            self.root, ProblemIngestionEngine(self.root).ingest()
        )
        candidates = ProblemDeduplicator().deduplicate(candidates)
        evaluator = ProblemReadinessEvaluator()
        checked = [
            candidate
            if evaluator.evaluate(candidate, self.root).valid
            else ProblemCandidate(**{**asdict(candidate), "status": "BLOCKED"})
            for candidate in candidates
        ]
        classifications = ImplementationGapDetector().detect(self.root, checked)
        dispositions = {item.problem_id: item.disposition for item in classifications}
        checked = [
            candidate
            if dispositions.get(candidate.problem_id)
            not in {
                CandidateDisposition.ABSTRACT_CONTRACT,
                CandidateDisposition.TEST_STUB,
            }
            else ProblemCandidate(**{**asdict(candidate), "status": "BLOCKED"})
            for candidate in checked
        ]
        self.store.save(checked)
        return checked


@dataclass(frozen=True)
class IdleSupervisorPolicy:
    interval_seconds: float = 5.0
    max_idle_seconds: float = 60.0


class RepositoryChangeWatcher:
    def __init__(self, root: Path):
        self.root = root
        self._fingerprint = self._current()

    def changed(self) -> bool:
        current = self._current()
        changed = current != self._fingerprint
        self._fingerprint = current
        return changed

    def _current(self) -> str:
        paths = sorted(
            str(path.relative_to(self.root)) for path in self.root.rglob("*.py")
        )
        return hashlib.sha256("|".join(paths).encode("utf-8")).hexdigest()


class ProblemSupersessionPolicy:
    def apply(
        self, candidates: list[ProblemCandidate], completed_ids: set[str]
    ) -> list[ProblemCandidate]:
        return [
            candidate
            if candidate.problem_id not in completed_ids
            else ProblemCandidate(**{**asdict(candidate), "status": "SUPERSEDED"})
            for candidate in candidates
        ]


class CandidateDisposition:
    ABSTRACT_CONTRACT = "ABSTRACT_CONTRACT"
    PROTOCOL_CONTRACT = "PROTOCOL_CONTRACT"
    INTENTIONAL_STUB = "INTENTIONAL_STUB"
    TEST_STUB = "TEST_STUB"
    FALLBACK_SENTINEL = "FALLBACK_SENTINEL"
    REAL_IMPLEMENTATION_GAP = "REAL_IMPLEMENTATION_GAP"
    DEAD_CODE = "DEAD_CODE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


@dataclass(frozen=True)
class AbstractContractEvidence:
    path: str
    symbol: str
    reason: str


@dataclass(frozen=True)
class CandidateClassification:
    problem_id: str
    disposition: str
    evidence: tuple[AbstractContractEvidence, ...] = ()
    callers: tuple[str, ...] = ()


class CallerEvidenceAnalyzer:
    def callers(self, root: Path, symbol: str) -> tuple[str, ...]:
        result = []
        for path in root.rglob("*.py"):
            if any(part in {"__pycache__", "build", "dist"} for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if symbol in text:
                result.append(str(path))
        return tuple(sorted(set(result)))


class TestEvidenceAnalyzer:
    def is_test_path(self, path: str) -> bool:
        return "tests" in Path(path).parts


class ContractMarkerClassifier:
    def classify(self, root: Path, candidate: Problem) -> CandidateClassification:
        path = Path(candidate.evidence[0]) if candidate.evidence else root
        evidence = AbstractContractEvidence(
            str(path), path.stem, "marker requires classification"
        )
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, SyntaxError):
            return CandidateClassification(
                candidate.problem_id,
                CandidateDisposition.INSUFFICIENT_EVIDENCE,
                (evidence,),
            )
        methods = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        abstract = any(
            any(isinstance(node, ast.Raise) for node in ast.walk(method))
            for method in methods
        )
        callers = CallerEvidenceAnalyzer().callers(root, path.stem)
        if TestEvidenceAnalyzer().is_test_path(str(path)):
            disposition = CandidateDisposition.TEST_STUB
        elif abstract and path.stem in {"executor", "state_store"}:
            disposition = CandidateDisposition.ABSTRACT_CONTRACT
        elif abstract:
            disposition = CandidateDisposition.REAL_IMPLEMENTATION_GAP
        else:
            disposition = CandidateDisposition.INSUFFICIENT_EVIDENCE
        return CandidateClassification(
            candidate.problem_id, disposition, (evidence,), callers
        )


class ImplementationGapDetector:
    def detect(
        self, root: Path, candidates: Sequence[ProblemCandidate | Problem]
    ) -> list[CandidateClassification]:
        return [
            ContractMarkerClassifier().classify(
                root,
                candidate.as_problem()
                if isinstance(candidate, ProblemCandidate)
                else candidate,
            )
            for candidate in candidates
        ]


class ClosedProblemRegistry:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def close(self, problem_id: str, disposition: str) -> None:
        values = self.load()
        values[problem_id] = disposition
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(values, sort_keys=True, indent=2), encoding="utf-8"
        )
