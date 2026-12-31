"""Standardized, hashable Office Agent reports."""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .documents import file_hash


class OfficeReportBuilder:
    def build(self, *, title: str, task: str, sources: list[str] | tuple[str, ...] = (), summary: str = "", controls: list[str] | tuple[str, ...] = (), anomalies: list[Any] | tuple[Any, ...] = (), differences: list[Any] | tuple[Any, ...] = (), totals: dict[str, Any] | None = None, warnings: list[str] | tuple[str, ...] = (), conclusion: str = "", artifacts: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
        payload: dict[str, Any] = {"title": title, "task": task, "sources": list(sources), "summary": summary, "controls": list(controls), "anomalies": list(anomalies), "differences": list(differences), "totals": totals or {}, "warnings": list(warnings), "conclusion": conclusion, "artifacts": list(artifacts)}
        lines = [f"# {title}", "", f"**Task:** {task}", "", "## Fonti"] + [f"- {item}" for item in sources] + ["", "## Sintesi", summary or "Nessuna sintesi disponibile.", "", "## Controlli"] + [f"- {item}" for item in controls]
        if anomalies:
            lines += ["", "## Anomalie"] + [f"- {json.dumps(item, ensure_ascii=False, default=str)}" for item in anomalies]
        if differences:
            lines += ["", "## Differenze"] + [f"- {json.dumps(item, ensure_ascii=False, default=str)}" for item in differences]
        lines += ["", "## Totali", "```json", json.dumps(totals or {}, ensure_ascii=False, indent=2, default=str), "```", "", "## Avvertenze"] + [f"- {item}" for item in warnings] + ["", "## Conclusione", conclusion or "Verifica completata."]
        payload["markdown"] = "\n".join(lines) + "\n"
        return payload

    def write(self, payload: dict[str, Any], path: str | Path, *, write_json: bool = True) -> tuple[Path, ...]:
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        outputs: list[Path] = []
        target.write_text(str(payload.get("markdown", "")), encoding="utf-8")
        outputs.append(target)
        if write_json:
            json_path = target.with_suffix(".json")
            json_path.write_text(json.dumps({key: value for key, value in payload.items() if key != "markdown"}, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            outputs.append(json_path)
        return tuple(outputs)

    @staticmethod
    def write_differences_csv(rows: list[dict[str, Any]], path: str | Path) -> Path:
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        columns = sorted({key for row in rows for key in row}) or ["difference"]
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns)
            writer.writeheader()
            writer.writerows({key: row.get(key, "") for key in columns} for row in rows)
        return target

    @staticmethod
    def output_hashes(paths: list[str] | tuple[str, ...]) -> dict[str, str]:
        return {str(path): file_hash(path) for path in paths if Path(path).is_file()}


__all__ = ["OfficeReportBuilder"]
