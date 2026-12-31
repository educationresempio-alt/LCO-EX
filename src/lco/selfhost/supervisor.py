from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .completion_model import CompletionReport
from .persistence import SelfHostPersistence
from .project_probe import ProjectProbe


@dataclass
class SelfHostedSupervisor:
    root: Path
    state_dir: Path | None = None

    def __post_init__(self) -> None:
        self.root = self.root.resolve()
        self.persistence = SelfHostPersistence(self.state_dir or self.root / "docs/memory/selfhost")

    def analyze(self) -> CompletionReport:
        report = CompletionReport(ProjectProbe(self.root).analyze())
        self.persistence.write("state.json", report.as_dict())
        self.persistence.write("findings.json", {"gaps": report.score.as_dict()["gaps"]})
        return report

    def run(self, max_cycles: int = 30) -> CompletionReport:
        report = self.analyze()
        report.cycles = 1
        report.status = "STABLE" if report.score.stable else "GAPS_IDENTIFIED"
        self.persistence.write("COMPLETION_REPORT.json", report.as_dict())
        return report

    def status(self) -> dict[str, object]:
        return self.persistence.read("state.json") or {"status": "NOT_ANALYZED"}
