from pathlib import Path

from lco.runtime.backlog_engine import Problem
from lco.runtime.evidence_synthesis import (
    BacklogRefreshEngine,
    EvidenceFingerprint,
    EvidenceProblemSynthesizer,
    ProblemDeduplicator,
    ProblemReadinessEvaluator,
)


def test_fingerprint_and_deduplication_are_deterministic(tmp_path: Path):
    problem = Problem("p1", "todo", 50, 50, 50, 20, evidence=("README.md",))
    candidates = EvidenceProblemSynthesizer().synthesize(tmp_path, [problem])
    assert candidates[0].fingerprint == EvidenceFingerprint.create(
        "p1", ("README.md",), "todo"
    )
    assert len(ProblemDeduplicator().deduplicate(candidates + candidates)) == 1


def test_missing_evidence_is_blocked(tmp_path: Path):
    problem = Problem("p1", "todo", 50, 50, 50, 20, evidence=("missing.py",))
    candidate = EvidenceProblemSynthesizer().synthesize(tmp_path, [problem])[0]
    result = ProblemReadinessEvaluator().evaluate(candidate, tmp_path)
    assert not result.valid
    assert result.status == "BLOCKED"


def test_refresh_persists_live_candidates(tmp_path: Path):
    (tmp_path / "sample.py").write_text("# TODO: contract\n", encoding="utf-8")
    candidates = BacklogRefreshEngine(tmp_path).refresh()
    assert candidates
    assert (tmp_path / ".lco-state" / "supervisor" / "problems.json").exists()
