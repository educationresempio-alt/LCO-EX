"""Unattended entry point for the persistent Codex supervisor.

Usage (from a sandbox workspace)::

    python -m lco.supervisor --unattended --state .lco-state/codex-supervisor \
        --prompt-dir prompts --max-iterations 10

The command never auto-approves a Human Gate and uses only the safe
workspace-write Codex sandbox.  A stop file or Ctrl+C causes a cooperative
shutdown and a persisted summary is always emitted.
"""
from __future__ import annotations

import argparse
import json
import signal
from pathlib import Path

from .supervision import CodexCliResolver, DevelopmentSupervisor, SupervisorBudget


def _first_prompt(directory: Path) -> Path:
    candidates = sorted(
        item for item in directory.iterdir()
        if item.is_file() and item.suffix.casefold() in {".txt", ".md"} and not item.name.casefold().startswith("decision")
    )
    if not candidates:
        raise FileNotFoundError(f"nessun prompt .txt/.md in {directory}")
    return candidates[0]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m lco.supervisor")
    parser.add_argument("--unattended", action="store_true", help="abilita solo attività safe-auto; Human Gate sospende")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--state", type=Path, default=Path(".lco-state/codex-supervisor"), help="directory persistente dello stato")
    parser.add_argument("--prompt", type=Path, default=None)
    parser.add_argument("--prompt-dir", type=Path, default=None)
    parser.add_argument("--log-dir", type=Path, default=None)
    parser.add_argument("--stop-file", type=Path, default=None)
    parser.add_argument("--max-runtime", type=float, default=None)
    parser.add_argument("--max-iterations", type=int, default=20)
    parser.add_argument("--idle-warning", type=float, default=45.0)
    parser.add_argument("--idle-timeout", type=float, default=120.0)
    parser.add_argument("--hard-timeout", type=float, default=900.0)
    parser.add_argument("--resume", action="store_true", help="riprende lo stato persistente; se il CLI lo consente usa la stessa sessione")
    parser.add_argument("--discover", action="store_true", help="stampa solo lo stato del Codex CLI")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.discover:
        print(json.dumps(CodexCliResolver().discover().as_dict(), ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    workspace = args.workspace.expanduser().resolve()
    prompt = args.prompt.expanduser().resolve() if args.prompt else _first_prompt((args.prompt_dir or workspace).expanduser().resolve())
    budget = SupervisorBudget(
        max_iterations=args.max_iterations,
        max_total_iterations=args.max_iterations,
        max_total_runtime_seconds=args.max_runtime,
        idle_warning_seconds=args.idle_warning,
        idle_timeout_seconds=args.idle_timeout,
        hard_timeout_seconds=args.hard_timeout,
    ).validate()
    supervisor = DevelopmentSupervisor(
        workspace,
        state_dir=args.state,
        budget=budget,
        unattended=args.unattended,
        persist_session=True,
        stop_path=args.stop_file,
        log_dir=args.log_dir,
    )

    def stop(_signum: int, _frame: object) -> None:
        supervisor.request_stop()

    signal.signal(signal.SIGINT, stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop)
    try:
        if args.resume:
            # Explicit operator action is the only path allowed to clear an
            # external STOP request; unattended startup never auto-approves.
            supervisor.stop_path.unlink(missing_ok=True)
        state = supervisor.start(
            prompt,
            current_version="",
            milestone="UNATTENDED_CODEX",
            max_iterations=args.max_iterations,
            resume_existing=args.resume,
        )
        summary_md, summary_json = supervisor.write_summary(state)
        payload = supervisor.watch_payload()
        payload["summary"] = {"markdown": str(summary_md), "json": str(summary_json)}
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if state.status.value in {"COMPLETE", "WAITING_USER", "STOPPED"} else 1
    finally:
        supervisor.close()


if __name__ == "__main__":
    raise SystemExit(main())
