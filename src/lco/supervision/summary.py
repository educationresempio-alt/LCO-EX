"""Human-readable unattended session summaries."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import SupervisorLoopState


def build_session_summary(state: SupervisorLoopState, *, state_dir: str | Path, resource_trend: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "loop_id": state.loop_id,
        "status": state.status.value,
        "unattended": state.unattended,
        "current_iteration": state.current_iteration,
        "current_version": state.current_version,
        "current_milestone": state.current_milestone,
        "decision": state.decision.value if state.decision else None,
        "started_at": state.started_at,
        "updated_at": state.updated_at,
        "current_prompt": state.current_prompt,
        "current_prompt_hash": state.current_prompt_hash,
        "completed_prompt_hashes": list(state.completed_prompt_hashes),
        "prompt_runs": dict(state.prompt_runs),
        "retries": state.retries,
        "resume_count": state.resume_count,
        "restart_count": state.restart_count,
        "human_gate": state.human_gate,
        "failure_reason": state.failure_reason,
        "recovery_reason": state.recovery_reason,
        "budget_counters": dict(state.budget_counters),
        "last_report": state.last_report,
        "next_prompt": state.next_prompt,
        "resource_trend": resource_trend or {},
        "state_dir": str(Path(state_dir).expanduser().resolve()),
        "surf_writes": 0,
    }


def write_session_summary(state: SupervisorLoopState, *, state_dir: str | Path, resource_trend: dict[str, Any] | None = None) -> tuple[Path, Path]:
    directory = Path(state_dir).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    payload = build_session_summary(state, state_dir=directory, resource_trend=resource_trend)
    stem = f"LCO_UNATTENDED_SESSION_{state.loop_id}_SUMMARY"
    json_path = directory / f"{stem}.json"
    md_path = directory / f"{stem}.md"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = [
        f"# LCO unattended session {state.loop_id}",
        "",
        f"- Stato: `{state.status.value}`",
        f"- Versione: `{state.current_version}`",
        f"- Milestone: `{state.current_milestone}`",
        f"- Iterazioni: `{state.current_iteration}`",
        f"- Decisione: `{state.decision.value if state.decision else 'nessuna'}`",
        f"- Retry: `{state.retries}` · Resume: `{state.resume_count}` · Restart: `{state.restart_count}`",
        f"- Human Gate: `{state.human_gate or 'nessuno'}`",
        f"- Stop/error: `{state.failure_reason or 'nessuno'}`",
        "- SURF_WRITES: `0`",
        "",
        "## Evidenze",
        "",
        f"- Report: `{state.last_report or 'nessuno'}`",
        f"- Prompt successivi: `{state.next_prompt or 'nessuno'}`",
        f"- Resource trend: `{json.dumps(resource_trend or {}, ensure_ascii=False, sort_keys=True)}`",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path
