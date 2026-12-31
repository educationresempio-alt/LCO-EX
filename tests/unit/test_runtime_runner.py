from pathlib import Path
from lco.runtime import LcoRuntime, RuntimeConfig, ContinuousEngineeringRunner, Problem
from lco.runtime.continuous_runner import ProblemIngestionEngine


def test_runner_persists_work_packages(tmp_path: Path):
    runtime = LcoRuntime(RuntimeConfig(tmp_path, max_cycle_count=3))
    report = ContinuousEngineeringRunner(runtime, tmp_path, max_cycles=2).run(
        [Problem("p", "demo", 80, 70, 40, 10)]
    )
    assert len(report.cycles) == 1
    assert (tmp_path / "work-packages" / "cycle-1.json").exists()
    assert (tmp_path / "runtime_run_report.json").exists()


def test_runner_is_bounded(tmp_path: Path):
    runtime = LcoRuntime(RuntimeConfig(tmp_path, max_cycle_count=2))
    report = ContinuousEngineeringRunner(runtime, tmp_path, max_cycles=4).run(
        [Problem(str(i), "demo", 50, 50, 20, 10) for i in range(4)]
    )
    assert report.cycles[0].status == "PROPOSED"


def test_ingestion_ignores_marker_catalog_text(tmp_path: Path):
    source = tmp_path / "scanner.py"
    source.write_text(
        'MARKERS = ("TODO", "FIXME", "NotImplementedError")\n',
        encoding="utf-8",
    )
    problems = ProblemIngestionEngine(tmp_path).ingest()
    assert [problem.problem_id for problem in problems] == ["PA-002"]


def test_ingestion_detects_actual_not_implemented_raise(tmp_path: Path):
    source = tmp_path / "contract.py"
    source.write_text(
        "def execute():\n    raise NotImplementedError\n",
        encoding="utf-8",
    )
    problems = ProblemIngestionEngine(tmp_path).ingest()
    assert problems[0].problem_id == "evidence-contract"
    assert problems[0].title == "Review incomplete contract in contract.py"
