"""Governed handlers used by Office Agent workflow definitions."""
from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lco.workflows.models import StepResult, WorkflowRun, WorkflowStep

from .documents import compare_documents, document_text, file_hash, read_document, write_docx
from .models import ActionPreview, OfficeMode
from .reporting import OfficeReportBuilder
from .spreadsheet import compare_spreadsheets, read_spreadsheet


class OfficeOperations:
    """Workspace-confined, non-REAL Office Agent operations."""

    def __init__(self, workspace: str | Path, state_dir: str | Path | None = None) -> None:
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.state_dir = (Path(state_dir) if state_dir is not None else self.workspace / ".lco-office").expanduser().resolve()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.report_builder = OfficeReportBuilder()

    def safe_path(self, value: str | Path, *, must_exist: bool = False) -> Path:
        candidate = Path(value)
        target = (self.workspace / candidate if not candidate.is_absolute() else candidate).expanduser().resolve()
        if target != self.workspace and self.workspace not in target.parents:
            raise ValueError(f"percorso fuori workspace Office: {target}")
        if must_exist and not target.is_file():
            raise FileNotFoundError(target)
        return target

    def input_hashes(self, values: Any) -> dict[str, str]:
        found: list[Path] = []
        def visit(value: Any) -> None:
            if isinstance(value, (str, Path)):
                try:
                    path = self.safe_path(value)
                except (ValueError, OSError):
                    return
                if path.is_file():
                    found.append(path)
            elif isinstance(value, dict):
                for item in value.values():
                    visit(item)
            elif isinstance(value, (list, tuple)):
                for item in value:
                    visit(item)
        visit(values)
        return {str(path): file_hash(path) for path in sorted(set(found), key=str)}

    def spreadsheet_read(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        source = self.safe_path(str(values.get("path", "")), must_exist=True)
        document = read_spreadsheet(source)
        payload = document.as_dict()
        payload["input_hash"] = file_hash(source)
        payload["totals"] = document.totals()
        return StepResult(payload, metadata={"input_hashes": {str(source): payload["input_hash"]}, "mode": "VERIFY"})

    def spreadsheet_compare(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        left_path = self.safe_path(str(values.get("left", "")), must_exist=True)
        right_path = self.safe_path(str(values.get("right", "")), must_exist=True)
        result = compare_spreadsheets(read_spreadsheet(left_path), read_spreadsheet(right_path), key=str(values.get("key", "")) or None)
        result["input_hashes"] = {str(left_path): file_hash(left_path), str(right_path): file_hash(right_path)}
        return StepResult(result, metadata={"input_hashes": result["input_hashes"], "mode": "VERIFY"})

    def reconcile(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        sources = values.get("sources", [])
        if not isinstance(sources, (list, tuple)):
            sources = [values.get("left", ""), values.get("right", "")]
        paths = [self.safe_path(str(item), must_exist=True) for item in sources if str(item).strip()]
        if len(paths) < 2:
            raise ValueError("la riconciliazione richiede almeno due fonti")
        base = read_spreadsheet(paths[0])
        comparisons: list[dict[str, Any]] = []
        for path in paths[1:]:
            comparisons.append(compare_spreadsheets(base, read_spreadsheet(path), key=str(values.get("key", "")) or None))
        mismatches = [item for comparison in comparisons for item in comparison["differences"]]
        totals = {"base": base.totals(), "sources": [read_spreadsheet(path).totals() for path in paths]}
        hashes = {str(path): file_hash(path) for path in paths}
        output = {"summary": {"sources": len(paths), "mismatch_count": len(mismatches), "consistent": not mismatches}, "differences": mismatches, "totals": totals, "warnings": [warning for path in paths for warning in read_spreadsheet(path).warnings], "source_references": [str(path) for path in paths], "input_hashes": hashes}
        return StepResult(output, metadata={"input_hashes": hashes, "mode": "VERIFY"})

    def report(self, _step: WorkflowStep, run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self.safe_path(str(values.get("path", "office-report.md")))
        payload = values.get("payload")
        if not isinstance(payload, dict):
            payload = {"summary": str(payload or values.get("body", "")), "sources": list(self.input_hashes(run.inputs))}
        report = self.report_builder.build(title=str(values.get("title", "LCO Office Report")), task=str(values.get("task", run.inputs.get("objective", "Office operation"))), sources=[str(item) for item in payload.get("source_references", payload.get("sources", []))], summary=json.dumps(payload.get("summary", payload), ensure_ascii=False, default=str), controls=["lettura locale", "normalizzazione", "verifica hash"], anomalies=list(payload.get("warnings", [])), differences=list(payload.get("differences", [])), totals=payload.get("totals", {}), warnings=list(payload.get("warnings", [])), conclusion="Risultato verificato in workspace; nessuna azione REAL eseguita.")
        outputs = self.report_builder.write(report, target)
        return StepResult({"report": str(outputs[0]), "json": str(outputs[1]), "hashes": self.report_builder.output_hashes([str(item) for item in outputs])}, tuple(str(item) for item in outputs), metadata={"mode": "VERIFY"})

    def document_generate(self, _step: WorkflowStep, run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        target = self.safe_path(str(values.get("path", "office-document.docx")))
        if target.suffix.casefold() != ".docx":
            raise ValueError("document generation richiede un output .docx")
        data = values.get("data", values.get("payload", ""))
        if isinstance(data, dict):
            paragraphs = [f"{key}: {json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else value}" for key, value in data.items()]
        elif isinstance(data, list):
            paragraphs = [str(item) for item in data]
        else:
            paragraphs = [str(data)]
        write_docx(target, title=str(values.get("title", "LCO Office Document")), paragraphs=paragraphs)
        digest = file_hash(target)
        return StepResult({"path": str(target), "hash": digest, "size": target.stat().st_size, "source_inputs": self.input_hashes(run.inputs)}, (str(target),), metadata={"mode": "PREPARE", "hash": digest})

    def document_compare(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        left, right = (self.safe_path(str(values.get(key, "")), must_exist=True) for key in ("left", "right"))
        result = compare_documents(read_document(left), read_document(right))
        result["input_hashes"] = {str(left): file_hash(left), str(right): file_hash(right)}
        return StepResult(result, metadata={"input_hashes": result["input_hashes"], "mode": "VERIFY"})

    def browser_compare(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        page_text = str(values.get("page_text", ""))
        local_value = str(values.get("local_path", "")).strip()
        if not local_value:
            return StepResult({"matched": False, "reason": "nessuna fonte locale indicata", "page_text": page_text})
        local = self.safe_path(local_value, must_exist=True)
        local_text = document_text(read_document(local))
        marker = str(values.get("marker", "")).strip()
        matched = marker.casefold() in page_text.casefold() if marker else any(line.strip() and line.strip().casefold() in page_text.casefold() for line in local_text.splitlines())
        return StepResult({"matched": matched, "page_text": page_text, "local_path": str(local), "local_hash": file_hash(local), "marker": marker})

    def action_preview(self, _step: WorkflowStep, _run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        mode = OfficeMode(str(values.get("mode", OfficeMode.REAL.value)))
        preview = ActionPreview(str(values.get("action_id", f"office-action-{_run.run_id}")), str(values.get("operation", "Preparazione operazione")), str(values.get("target", "workspace")), mode, tuple(str(item) for item in values.get("files", []) if isinstance(item, (str, Path))), int(values.get("records", 0)), tuple(str(item) for item in values.get("changes", []) if isinstance(item, (str, int))), "HIGH" if mode is OfficeMode.REAL else "LOW")
        return StepResult({"preview": preview.as_dict(), "status": "WAITING_USER", "real_enabled": False}, metadata={"mode": mode.value, "human_gate": "REAL_ACTION"})

    def audit(self, _step: WorkflowStep, run: WorkflowRun, values: dict[str, Any]) -> StepResult:
        # Never reuse a run input named ``path``: for Office workflows that is
        # often an input spreadsheet and must remain read-only.  Audit output
        # has its own explicit namespace.
        target = self.safe_path(str(values.get("audit_path") or f".lco-office-audit/{run.run_id}.json"))
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"run_id": run.run_id, "user_task": run.inputs.get("objective", ""), "workflow": run.workflow_id, "agent": run.agent_id, "provider": run.provider, "model": run.model, "input_files": self.input_hashes(run.inputs), "outputs": run.outputs, "output_artifacts": list(run.artifacts), "steps": [step.as_dict() for step in run.steps], "decisions": run.decisions, "warnings": run.warning, "errors": run.error, "final_status": run.status.value, "created_at": datetime.now(UTC).isoformat()}
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return StepResult({"audit_path": str(target), "hash": file_hash(target)}, (str(target),), metadata={"audit": True})


__all__ = ["OfficeOperations"]
