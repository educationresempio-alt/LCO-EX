"""Evidence and decision collection after each Codex run."""
from __future__ import annotations

import json
import os
from fnmatch import fnmatch
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import CodexRun, SupervisorDecision


class DecisionParseError(ValueError):
    """A supervisor decision is missing or does not satisfy the contract."""


@dataclass
class CollectedResult:
    status: str
    report_paths: tuple[str, ...] = ()
    artifact_paths: tuple[str, ...] = ()
    decision_path: str | None = None
    decision: SupervisorDecision | None = None
    test_summary: dict[str, int] = field(default_factory=dict)
    evidence_quality: str = "NONE"
    blockers: tuple[str, ...] = ()
    human_action_required: tuple[str, ...] = ()
    summary: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status,
            "report_paths": list(self.report_paths),
            "artifact_paths": list(self.artifact_paths),
            "decision_path": self.decision_path,
            "decision": self.decision.as_dict() if self.decision else None,
            "test_summary": self.test_summary,
            "evidence_quality": self.evidence_quality,
            "blockers": list(self.blockers),
            "human_action_required": list(self.human_action_required),
            "summary": self.summary,
        }


class DecisionAdapter:
    """Strict adapter for the JSON decision contract."""

    def parse_file(self, path: str | Path) -> SupervisorDecision:
        candidate = Path(path).expanduser().resolve()
        if not candidate.is_file():
            raise DecisionParseError(f"decision file non trovato: {candidate}")
        try:
            payload = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DecisionParseError(f"decision non leggibile: {exc}") from exc
        if not isinstance(payload, dict):
            raise DecisionParseError("decision JSON deve essere un oggetto")
        try:
            return SupervisorDecision.from_dict(payload)
        except (TypeError, ValueError) as exc:
            raise DecisionParseError(str(exc)) from exc


class ResultCollector:
    """Find concrete reports/artifacts; stdout alone is never PASS evidence."""

    REPORT_PATTERNS = ("LCO_*FINAL_REPORT.json", "*FINAL_REPORT.json", "golden-e2e*.json", "*report*.json")
    DECISION_NAMES = ("decision.json", "supervisor-decision.json", "LCO_LUNA_DECISION_*.json", "LCO_DECISION_*.json")

    def __init__(self, workspace: str | Path, *, decision_adapter: DecisionAdapter | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.decision_adapter = decision_adapter or DecisionAdapter()

    _baseline: dict[Path, tuple[int, int, int]] | None = None

    def _inventory(self, patterns: tuple[str, ...]) -> dict[Path, tuple[int, int, int]]:
        found = {}
        for folder, dirs, names in os.walk(self.workspace):
            dirs[:] = [d for d in dirs if d not in {".git", "__pycache__", "node_modules", ".venv"}]
            for name in names:
                if not any(fnmatch(name, pattern) for pattern in patterns):
                    continue
                path = Path(folder) / name
                try:
                    if path.is_symlink() or not path.resolve().is_relative_to(self.workspace):
                        continue
                    st = path.stat()
                    found[path] = (st.st_mtime_ns, st.st_size, st.st_ino)
                except OSError:
                    continue
        return found

    def begin(self) -> None:
        """Capture pre-run evidence independently of Windows wall-clock granularity."""
        self._baseline = self._inventory(self.REPORT_PATTERNS + self.DECISION_NAMES)

    def _files(self, patterns: tuple[str, ...], started_at: str) -> list[Path]:
        inventory = self._inventory(patterns)
        if self._baseline is not None:
            files = [p for p, stamp in inventory.items() if self._baseline.get(p) != stamp]
        else:
            try:
                started = datetime.fromisoformat(started_at).timestamp()
            except (TypeError, ValueError, OSError):
                return []
            files = [p for p, stamp in inventory.items() if stamp[0] / 1e9 + 0.001 >= started]
        return sorted(files, key=lambda p: inventory[p][0])

    def _decision_candidates(self, started_at: str) -> list[Path]:
        return self._files(self.DECISION_NAMES, started_at)

    @staticmethod
    def _test_counts(payload: object) -> dict[str, int]:
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        def walk(value: object) -> None:
            if isinstance(value, dict):
                for key, item in value.items():
                    key_lower = str(key).casefold()
                    if key_lower in counts and isinstance(item, int) and not isinstance(item, bool):
                        counts[key_lower] += item
                    walk(item)
            elif isinstance(value, list):
                for item in value:
                    walk(item)
        walk(payload)
        return counts

    def collect(self, run: CodexRun) -> CollectedResult:
        reports = self._files(self.REPORT_PATTERNS, run.started_at)
        parsed: list[dict[str, Any]] = []
        blockers: list[str] = []
        human: list[str] = []
        for report in reports:
            try:
                payload = json.loads(report.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                blockers.append(f"report non valido {report.name}: {exc}")
                continue
            if isinstance(payload, dict):
                parsed.append(payload)
                status = str(payload.get("status", "")).upper()
                if status in {"FAIL", "FAILED", "BLOCKED", "PARTIAL", "NOT_VERIFIED"}:
                    blockers.append(f"{report.name}: {status}")
                text = json.dumps(payload, ensure_ascii=False).upper()
                if "HUMAN_ACTION_REQUIRED" in text or "WAITING_USER" in text:
                    human.append(report.name)
        decisions = self._decision_candidates(run.started_at)
        decision: SupervisorDecision | None = None
        decision_path: str | None = None
        decision_error: str | None = None
        if decisions:
            decision_path = str(decisions[-1])
            try:
                decision = self.decision_adapter.parse_file(decisions[-1])
            except DecisionParseError as exc:
                decision_error = str(exc)
                blockers.append(decision_error)
        counts = {"passed": 0, "failed": 0, "skipped": 0}
        for payload in parsed:
            current = self._test_counts(payload)
            for key, value in current.items():
                counts[key] += value
        status = "PASS" if run.status.value == "COMPLETED" and parsed and not counts["failed"] and not decision_error else "UNVERIFIED"
        if run.status.value in {"FAILED", "TIMED_OUT", "STOPPED", "SAFE_ABORT"}:
            status = run.status.value
        evidence_quality = "HIGH" if reports else "NONE"
        if reports and not parsed:
            evidence_quality = "LOW"
        summary = run.result_summary.strip()[:1000]
        if blockers:
            status = "BLOCKED" if status == "PASS" else status
        return CollectedResult(status, tuple(str(item) for item in reports), (), decision_path, decision, counts, evidence_quality, tuple(blockers), tuple(human), summary)
