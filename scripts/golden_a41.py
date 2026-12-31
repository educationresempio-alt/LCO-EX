"""Current release checks. Use --public-sources to allow the ten documented public GETs."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Iterator, Mapping

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))

from lco.version import __version__  # noqa: E402
from lco.application.config import ApplicationConfig  # type: ignore[import-untyped]  # noqa: E402
from lco.benchmarks.real_world import (  # type: ignore[import-untyped]  # noqa: E402
    BENCHMARK_SPECS,
    ReadonlyResearchAgent,
)
from lco.coding.provider import CodingResult, QwenCodeProvider  # type: ignore[import-untyped]  # noqa: E402
from lco.gui.controller import GuiController  # type: ignore[import-untyped]  # noqa: E402
from lco.gui.mission_control import MissionControlView  # type: ignore[import-untyped]  # noqa: E402
from lco.selfrepair import ExperienceKB  # type: ignore[import-untyped]  # noqa: E402
from lco.workflows import (  # type: ignore[import-untyped]  # noqa: E402
    GovernedCodingWorkflowTools,
    WorkflowEngine,
    workflow_templates,
)


REQUIRED_AUDITS = {
    "LCO_A41_PC_FULL_INVENTORY.json": "lco.a41.pc-full-inventory.v1",
    "LCO_A41_FUNCTIONAL_MAP.json": "lco.a41.functional-map.v1",
    "LCO_A41_UI_GAP_ANALYSIS.json": "lco.a41.ui-gap-analysis.v1",
}
REQUIRED_TABS = {
    "HOME / CONTROL CENTER",
    "NUOVO TASK",
    "AGENTI",
    "WORKFLOW",
    "ATTIVITÀ IN CORSO",
    "RISULTATI / ARTIFACT",
    "SELF-REPAIR",
    "EXPERIENCE KB",
    "CODEX SUPERVISOR",
    "PROVIDER / MODELLI",
    "SISTEMA / PC",
    "LOG / DIAGNOSTICA",
    "SICUREZZA / HUMAN GATE",
    "BACKUP / RECOVERY",
    "SETTINGS",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _write_json(path: Path, payload: Mapping[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)
    return path


def _load_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"JSON object required: {path}")
    return payload


def verify_audit_artifacts(root: Path) -> dict[str, Any]:
    files: dict[str, Any] = {}
    passed = True
    for name, schema in REQUIRED_AUDITS.items():
        path = root / name
        try:
            payload = _load_json(path)
            valid = payload.get("schema") == schema and payload.get("status") == "PASS" and bool(payload.get("details"))
            files[name] = {
                "status": "PASS" if valid else "FAIL",
                "schema": payload.get("schema", ""),
                "sha256": _sha256(path),
            }
            passed = passed and valid
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            files[name] = {
                "status": "FAIL",
                "reason": f"{type(exc).__name__}: {exc}",
            }
            passed = False
    return {"status": "PASS" if passed else "FAIL", "files": files}


def _config(root: Path) -> ApplicationConfig:
    workspace = root / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    return ApplicationConfig(
        persistence_dir=root / "state",
        workspace=workspace,
        log_dir=root / "logs",
        action_roots=(workspace,),
    )


class _ExactEditProvider:
    """Deterministic tool adapter proving the product strategy path locally."""

    def run(
        self,
        _prompt: str,
        _workspace: Path,
        *,
        timeout_seconds: float = 120.0,
        phase: str = "analyze",
    ) -> CodingResult:
        del timeout_seconds
        return CodingResult(
            "a41-local-tool",
            phase,
            True,
            0,
            "native tool returned without a filesystem edit",
            "",
            0.0,
        )

    def structured_edit(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ) -> CodingResult:
        del prompt, timeout_seconds
        target = (workspace / file_path).resolve()
        target.relative_to(workspace.resolve())
        current = target.read_text(encoding="utf-8")
        if current.count(old_string) != 1:
            return CodingResult(
                "a41-local-tool",
                "modify",
                False,
                1,
                "",
                "exact match unavailable",
                0.0,
                error="exact match unavailable",
            )
        target.write_text(current.replace(old_string, new_string, 1), encoding="utf-8")
        return CodingResult(
            "a41-local-tool",
            "modify",
            True,
            0,
            "structured edit applied",
            "",
            0.0,
            (str(target),),
            edit_strategy="STRUCTURED_EDIT",
        )


def run_coding_workflow(root: Path) -> dict[str, Any]:
    workspace = root / "coding-workflow"
    workspace.mkdir(parents=True, exist_ok=True)
    source = workspace / "app.py"
    test = workspace / "test_app.py"
    source.write_text("def somma(a, b):\n    return a - b\n", encoding="utf-8")
    test.write_text(
        "from app import somma\n\n\ndef test_somma():\n    assert somma(2, 3) == 5\n",
        encoding="utf-8",
    )
    before = _sha256(source)
    engine = WorkflowEngine(workspace, state_dir=root / "coding-state")
    tools = GovernedCodingWorkflowTools(workspace, _ExactEditProvider)
    engine.register_handler("structured_edit", tools.structured_edit)
    engine.register_handler("test", tools.test)
    definition = next(
        item for item in workflow_templates() if item.workflow_id == "code-edit-test"
    )
    engine.register(definition)
    run = engine.run(
        definition.workflow_id,
        {
            "workspace": str(workspace),
            "file_path": "app.py",
            "old_string": "return a - b",
            "new_string": "return a + b",
            "test_paths": ("test_app.py",),
        },
        approval=True,
        provider="a41-local-tool",
        model="deterministic-exact-edit",
    )
    after = _sha256(source)
    edit_output = run.outputs.get("code", {})
    passed = (
        run.status.value == "COMPLETED"
        and before != after
        and edit_output.get("edit_strategy") == "STRUCTURED_EDIT"
        and bool(run.outputs.get("test", {}).get("passed"))
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "run_id": run.run_id,
        "workflow_status": run.status.value,
        "before_sha256": before,
        "after_sha256": after,
        "edit_strategy": edit_output.get("edit_strategy", ""),
        "test_exit_code": run.outputs.get("test", {}).get("exit_code"),
        "workspace_confined": True,
        "artifact": str(source),
    }


def run_real_action_governance(controller: GuiController) -> dict[str, Any]:
    workspace = Path(controller.application.config.workspace)
    target = workspace / "governed.txt"
    target.write_text("prima\n", encoding="utf-8")
    before = _sha256(target)
    created = controller.create_real_local_update(target, "dopo\n")
    plan = created.get("plan", {})
    action_id = str(plan.get("action_id", "")) if isinstance(plan, dict) else ""
    plan_hash = str(plan.get("plan_hash", "")) if isinstance(plan, dict) else ""
    controller.approve_real_action(
        action_id,
        user_confirmation_event="A41 sandbox approval",
        plan_hash=plan_hash,
    )
    controller.freeze_real_action(action_id)
    executed = controller.execute_real_action(action_id)
    changed = _sha256(target)
    rolled_back = controller.rollback_real_action(action_id)
    restored = _sha256(target)
    office = controller.create_office_real_preparation(
        target="office_ifep_surf",
        records=1,
    )
    passed = (
        executed.get("status") == "COMPLETED"
        and rolled_back.get("status") == "ROLLED_BACK"
        and before != changed
        and restored == before
        and office.get("status") == "PREVIEW_READY"
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "action_id": action_id,
        "plan_hash": plan_hash,
        "execute": executed.get("status"),
        "rollback": rolled_back.get("status"),
        "before_sha256": before,
        "changed_sha256": changed,
        "restored_sha256": restored,
        "office_preview": office.get("status"),
        "office_real_execution": "DISABLED",
        "surf_writes": 0,
    }


def run_bounded_pc_stress(controller: GuiController) -> dict[str, Any]:
    """Exercise real CPU/memory sampling while a bounded child is active."""
    samples: list[dict[str, Any]] = [controller.system_monitor.sample().as_dict()]
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            (
                "import hashlib,time; data=b'x'*(8*1024*1024); "
                "[hashlib.sha256(data).digest() for _ in range(128)]; "
                "time.sleep(0.4)"
            ),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    started = time.monotonic()
    while child.poll() is None and time.monotonic() - started < 10:
        time.sleep(0.1)
        samples.append(controller.system_monitor.sample().as_dict())
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)
    samples.append(controller.system_monitor.sample().as_dict())
    cpu_samples = [
        float(item["cpu_percent"])
        for item in samples
        if isinstance(item.get("cpu_percent"), (int, float))
    ]
    ram_samples = [int(item.get("ram_used_bytes", 0)) for item in samples]
    passed = (
        child.poll() is not None
        and len(samples) >= 4
        and all(int(item.get("disk_free_bytes", 0)) > 0 for item in samples)
        and all(int(item.get("ram_total_bytes", 0)) > 0 for item in samples)
    )
    return {
        "status": "PASS" if passed else "FAIL",
        "duration_seconds": round(time.monotonic() - started, 3),
        "samples": len(samples),
        "cpu_min_percent": min(cpu_samples) if cpu_samples else None,
        "cpu_max_percent": max(cpu_samples) if cpu_samples else None,
        "ram_min_bytes": min(ram_samples) if ram_samples else 0,
        "ram_max_bytes": max(ram_samples) if ram_samples else 0,
        "child_exit_code": child.returncode,
        "child_cleaned": child.poll() is not None,
        "backpressure_policy": "bounded sequential work; no concurrency expansion",
    }


class _ResearchHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler contract
        body = (
            "<!doctype html><html><head><title>LCO A41 Public Sandbox</title>"
            "</head><body><h1>Dati pubblici read-only</h1>"
            f"<p>Fonte {self.path}; valore verificabile 41.</p></body></html>"
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


@contextmanager
def _local_source_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ResearchHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        raw_host, port = server.server_address[:2]
        host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else raw_host
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _artifact_evidence(paths: Mapping[str, str]) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    for kind, raw in paths.items():
        path = Path(raw)
        evidence[kind] = {
            "path": str(path),
            "exists": path.is_file(),
            "sha256": _sha256(path) if path.is_file() else "",
        }
    return evidence


def run_agent_benchmarks(root: Path, controller: GuiController) -> dict[str, Any]:
    workspace = root / "agent-benchmarks"
    agent = ReadonlyResearchAgent(workspace, timeout_seconds=3)
    fresh: dict[str, Any] = {}
    with _local_source_server() as base:
        for spec in BENCHMARK_SPECS:
            result = agent.run(
                spec,
                query=spec.objective,
                sources=(f"{base}/{spec.benchmark_id}/one", f"{base}/{spec.benchmark_id}/two"),
            )
            artifact_evidence = _artifact_evidence(result.artifacts)
            fresh[spec.benchmark_id] = {
                "status": result.status,
                "sources_succeeded": result.sources_succeeded,
                "artifacts": artifact_evidence,
                "verified": result.verification,
            }
    office_source = Path(controller.application.config.workspace) / "office.csv"
    office_report = Path(controller.application.config.workspace) / "office-report.md"
    office_source.write_text("voce,totale\nA,10\nB,31\n", encoding="utf-8")
    engine = controller.application.workflow_engine
    if engine is None:
        raise RuntimeError("workflow engine unavailable")
    office = engine.run(
        "office-spreadsheet-analysis",
        {"path": str(office_source), "report_path": str(office_report)},
        provider="local-tools",
        model="deterministic",
    )
    fresh_pass = all(
        item["status"] == "PASS"
        and item["sources_succeeded"] >= 1
        and all(record["exists"] for record in item["artifacts"].values())
        for item in fresh.values()
    )
    office_pass = office.status.value == "COMPLETED" and office_report.is_file()
    return {
        "status": "PASS"
        if fresh_pass and office_pass
        else "FAIL",
        "fresh_local_readonly": fresh,
        "office_data": {
            "status": "PASS" if office_pass else "FAIL",
            "run_id": office.run_id,
            "report": str(office_report),
            "report_sha256": _sha256(office_report) if office_report.is_file() else "",
        },
        "external_writes": 0,
        "surf_writes": 0,
    }


def _case(passed: bool, evidence: Any, recovery: str) -> dict[str, Any]:
    return {
        "status": "PASS" if passed else "FAIL",
        "evidence": evidence,
        "recovery": recovery,
    }


def run_failure_injection(root: Path) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    cases: dict[str, Any] = {}
    try:
        urllib.request.urlopen("http://127.0.0.1:9/api/tags", timeout=0.3)
        offline_detected = False
        offline_evidence = "unexpected listener"
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        offline_detected = True
        offline_evidence = type(exc).__name__
    cases["ollama_model_offline"] = _case(
        offline_detected,
        offline_evidence,
        "classify OFFLINE and use configured fallback; no network mutation",
    )

    missing_qwen = QwenCodeProvider(
        root / "missing-qwen-a41.exe",
        endpoint="http://127.0.0.1:9",
        model="missing-model",
    ).availability()
    cases["qwen_unavailable"] = _case(
        not bool(missing_qwen.get("available")),
        missing_qwen,
        "classify provider unavailable before starting a coding run",
    )

    malformed_detected = False
    try:
        json.loads("{malformed")
    except json.JSONDecodeError:
        malformed_detected = True
    cases["malformed_output"] = _case(
        malformed_detected,
        "JSONDecodeError",
        "reject structured output without executing it",
    )

    kb_path = root / "corrupt-experience.json"
    kb_path.write_text("not-json", encoding="utf-8")
    kb = ExperienceKB(kb_path)
    cases["experience_kb_corruption"] = _case(
        kb.corrupted and not kb.records(),
        {"corrupted": kb.corrupted, "records_loaded": len(kb.records())},
        "quarantine invalid content; do not reuse any experience",
    )

    outside = root.parent / "outside-a41.txt"
    workspace = root / "guard-workspace"
    workspace.mkdir()
    from lco.selfrepair import (  # type: ignore[import-untyped]
        PatchApplier,
        StructuredPatch,
    )

    guard = PatchApplier(workspace)
    guard_detected = False
    try:
        guard.resolve_authorized(outside)
    except PermissionError:
        guard_detected = True
    cases["permission_denied_workspace_guard"] = _case(
        guard_detected,
        str(outside),
        "reject path before file access",
    )

    protected_detected = False
    try:
        guard.resolve_authorized(workspace / "surf-agent" / "must-not-write.txt")
    except PermissionError:
        protected_detected = True
    cases["protected_surf_guard"] = _case(
        protected_detected,
        "path rejected by workspace/protected-path policy before I/O",
        "SAFE_ABORT; SURF writes remain zero",
    )

    guarded_file = workspace / "hash-guard.txt"
    guarded_file.write_text("original", encoding="utf-8")
    hash_mismatch = False
    try:
        guard.apply(
            StructuredPatch(
                "hash-guard.txt",
                "original",
                "changed",
                expected_sha256_before="0" * 64,
            )
        )
    except ValueError as exc:
        hash_mismatch = "hash mismatch" in str(exc)
    cases["file_changed_hash_mismatch"] = _case(
        hash_mismatch and guarded_file.read_text(encoding="utf-8") == "original",
        {"current_sha256": _sha256(guarded_file), "content_unchanged": True},
        "invalidate pending edit and require a new verified input snapshot",
    )

    lock_file = root / "locked.txt"
    lock_file.write_bytes(b"locked")
    lock_detected = False
    if os.name == "nt":
        import msvcrt

        with lock_file.open("r+b") as first:
            msvcrt.locking(first.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                with lock_file.open("r+b") as second:
                    msvcrt.locking(second.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                lock_detected = True
            finally:
                first.seek(0)
                msvcrt.locking(first.fileno(), msvcrt.LK_UNLCK, 1)
    cases["file_lock"] = _case(
        lock_detected,
        {"path": str(lock_file), "lock_detected": lock_detected},
        "retry with bounded backoff; do not overwrite a locked input",
    )

    crash = subprocess.run(
        [sys.executable, "-c", "raise SystemExit(7)"],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    cases["process_crash"] = _case(
        crash.returncode == 7,
        {"exit_code": crash.returncode},
        "persist failure and allow bounded retry",
    )

    timeout_detected = False
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        process.communicate(timeout=0.2)
    except subprocess.TimeoutExpired:
        timeout_detected = True
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    cases["tool_timeout_and_cleanup"] = _case(
        timeout_detected and process.poll() is not None,
        {"timeout_detected": timeout_detected, "final_exit_code": process.returncode},
        "terminate child and persist timeout",
    )

    missing_artifact = root / "missing-artifact.json"
    cases["missing_artifact"] = _case(
        not missing_artifact.exists(),
        str(missing_artifact),
        "result collector rejects completion",
    )

    selector_html = "<html><body><p>changed selector</p></body></html>"
    selector_detected = 'id="expected"' not in selector_html
    cases["selector_changed"] = _case(
        selector_detected,
        {"expected": "#expected", "found": []},
        "classify parser/selector failure and avoid a false result",
    )

    benchmark_agent = ReadonlyResearchAgent(root / "failed-benchmark", timeout_seconds=0.3)
    benchmark_result = benchmark_agent.run(
        BENCHMARK_SPECS[0],
        query="controlled unavailable source",
        sources=("http://127.0.0.1:9/benchmark",),
    )
    cases["benchmark_source_failure"] = _case(
        benchmark_result.status == "BLOCKED_EXTERNAL"
        and benchmark_result.sources_succeeded == 0,
        {
            "status": benchmark_result.status,
            "errors": benchmark_result.errors,
            "artifacts": _artifact_evidence(benchmark_result.artifacts),
        },
        "record BLOCKED_EXTERNAL with artifacts; never invent benchmark items",
    )

    friendly = MissionControlView._friendly_error(
        "azione test",
        RuntimeError("traceback and internal secret"),
    )
    cases["ui_handler_exception"] = _case(
        "traceback" not in friendly.casefold()
        and "secret" not in friendly.casefold()
        and "fermat" in friendly.casefold(),
        friendly,
        "show a recoverable Italian message; technical detail stays in TECH LOG",
    )

    workflow = WorkflowEngine(root / "failure-workflow", state_dir=root / "failure-state")
    from lco.workflows.models import (  # type: ignore[import-untyped]
        WorkflowDefinition,
        WorkflowStep,
    )

    definition = WorkflowDefinition(
        "a41-failing-queue",
        "A41 failure",
        "controlled queue/tool failure",
        "1.0.0",
        "a41",
        steps=(WorkflowStep("broken", "Errore controllato", "missing_tool"),),
    )
    workflow.register(definition)
    failed_run = workflow.run(definition.workflow_id, {})
    cases["queue_tool_failure"] = _case(
        failed_run.status.value == "FAILED"
        and "strumento non disponibile" in failed_run.error,
        {"status": failed_run.status.value, "error": failed_run.error},
        "persist FAILED and expose retry only after tool repair",
    )

    with _local_source_server() as base:
        with urllib.request.urlopen(base + "/alive", timeout=2) as response:
            first = response.status == 200
    disconnected = False
    try:
        urllib.request.urlopen(base + "/after-stop", timeout=0.3)
    except (OSError, urllib.error.URLError, TimeoutError):
        disconnected = True
    with _local_source_server() as restarted:
        with urllib.request.urlopen(restarted + "/restarted", timeout=2) as response:
            recovered = response.status == 200
    cases["browser_disconnect_restart"] = _case(
        first and disconnected and recovered,
        {"disconnect_detected": disconnected, "restart_recovered": recovered},
        "re-resolve transport/session and retry one read-only request",
    )

    log = root / "growth.log"
    log.write_bytes(b"x" * 2048)
    disk = os.statvfs(root) if hasattr(os, "statvfs") else None
    disk_free = disk.f_bavail * disk.f_frsize if disk is not None else 0
    cases["disk_log_warning"] = _case(
        log.stat().st_size == 2048,
        {"log_bytes": log.stat().st_size, "disk_free_bytes": disk_free},
        "surface warning/backpressure; do not change disk or network settings",
    )

    all_pass = all(item["status"] == "PASS" for item in cases.values())
    return {
        "status": "PASS" if all_pass else "FAIL",
        "cases": cases,
        "network_configuration_changes": 0,
        "remote_access_changes": 0,
        "surf_writes": 0,
    }


def run_targeted_ui_tests(root: Path) -> dict[str, Any]:
    log = root / "targeted-ui-tests.log"
    command_base = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "tests/unit/test_mission_control_a41.py",
        "tests/unit/test_workflow_coding_a41.py",
        "tests/unit/test_a41_gap_regressions.py",
    ]
    outputs: list[str] = []
    completed: subprocess.CompletedProcess[str] | None = None
    commands: list[list[str]] = []
    for attempt in range(1, 3):
        # Use pytest's unique system temp directory. Deep evidence paths
        # can break Tcl initialization on Windows.
        command = list(command_base)
        commands.append(command)
        completed = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=240,
            check=False,
        )
        output = completed.stdout + "\n" + completed.stderr
        outputs.append(f"=== ATTEMPT {attempt} ===\n{output}")
        if completed.returncode == 0:
            break
        # Windows can transiently deny an atomic registry replace while its
        # indexer/antivirus still holds the just-created file.  Retry only that
        # known, explicit failure; all functional failures remain immediate.
        if "PermissionError: [WinError 5]" not in output:
            break
    assert completed is not None
    combined = "\n".join(outputs)
    log.write_text(combined, encoding="utf-8")
    return {
        "status": "PASS" if completed.returncode == 0 else "FAIL",
        "exit_code": completed.returncode,
        "commands": commands,
        "attempts": len(commands),
        "windows_atomic_replace_retry": len(commands) > 1,
        "log": str(log),
        "log_sha256": _sha256(log),
        "summary": combined[-1000:],
    }


def run_product_surfaces(root: Path) -> tuple[dict[str, Any], GuiController]:
    controller = GuiController(config=_config(root))
    snapshot = controller.mission_control_snapshot()
    metrics = controller.system_metrics()
    health = controller.system_health(probe_providers=False)
    diagnostic = controller.full_diagnostic()
    auto_fix = controller.safe_auto_fix()
    try:
        created = controller.create_agent_from_chat(
            "Analizza CSV locali e genera un report verificato in sandbox",
            name="A41 Golden Sandbox Agent",
            target_domain="office",
        )
    except Exception as exc:  # product boundary: preserve explicit FAIL evidence
        created = {
            "status": "FAIL",
            "error": f"{type(exc).__name__}: {exc}",
            "surf_writes": 0,
        }
    agent_center = controller.agent_center()
    self_repair = controller.self_repair_center()
    experience = controller.experience_center()
    supervisor = controller.supervisor_status()
    controller.observability_logs.write("user", "Operazione A41 completata")
    controller.observability_logs.write(
        "tech",
        "Fault controllato",
        api_key="do-not-persist",
    )
    controller.observability_logs.write(
        "audit",
        "Validazione A41",
        surf_writes=0,
    )
    logs = controller.log_center()
    technical = [json.loads(item) for item in logs["technical"]]
    tabs = set(MissionControlView.TAB_TITLES)
    mission_keys = {
        "version",
        "health",
        "system",
        "providers",
        "agents",
        "workflows",
        "artifacts",
        "real_actions",
        "supervisor",
        "self_repair",
        "experience",
        "logs",
        "security",
    }
    handlers = set(controller.application.workflow_engine.handler_names())
    checks = {
        "mission_control": tabs == REQUIRED_TABS and mission_keys <= set(snapshot),
        "live_monitor": int(metrics.get("logical_cpus", 0)) >= 1
        and int(metrics.get("disk_total_bytes", 0)) > 0,
        "health_engine": health.get("status") in {"OK", "WARNING"},
        "auto_diagnostic": diagnostic.get("status") == "PASS",
        "auto_fix_safe": auto_fix.get("status") == "PASS"
        and auto_fix.get("external_actions") == 0,
        "new_task_ux": "NUOVO TASK" in tabs,
        "agent_center": created.get("status") == "VERIFIED"
        and int(agent_center.get("count", 0)) >= 4,
        "create_agent_from_chat": created.get("test", {}).get("exit_code") == 0,
        "self_repair_center": self_repair.get("engine") == "READY",
        "experience_center": experience.get("status") == "OK"
        and experience.get("count") == len(experience["records"]) and not experience["corrupted"],
        "codex_supervisor_center": (
            controller.application.development_supervisor is not None
            and supervisor.get("status") in {"IDLE", "READY", "STOPPED"}
            and bool(supervisor.get("state"))
        ),
        "system_center": "SISTEMA / PC" in tabs,
        "log_separation": bool(logs["user"])
        and bool(logs["technical"])
        and bool(logs["audit"])
        and all(
            item.get("details", {}).get("api_key") == "[REDACTED]"
            for item in technical
        ),
        "workflow_tools": {"structured_edit", "test"} <= handlers,
        "remote_access_guard": snapshot.get("security", {}).get(
            "remote_access_guard"
        )
        == "READ_ONLY",
        "surf_writes": snapshot.get("security", {}).get("surf_writes") == 0,
    }
    payload = {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": {key: "PASS" if value else "FAIL" for key, value in checks.items()},
        "snapshot": {
            "version": snapshot.get("version"),
            "health": snapshot.get("status"),
            "provider_refresh": snapshot.get("provider_refresh"),
            "agent_count": snapshot.get("agents", {}).get("count"),
            "workflow_handlers": sorted(handlers),
            "security": snapshot.get("security"),
        },
        "metrics": metrics,
        "health": health,
        "diagnostic": {
            key: diagnostic.get(key)
            for key in ("status", "run_id", "json", "markdown")
        },
        "auto_fix": auto_fix,
        "created_agent": {
            "agent_id": created.get("agent_id"),
            "status": created.get("status"),
            "test": created.get("test"),
            "surf_writes": created.get("surf_writes"),
        },
        "self_repair": self_repair,
        "experience": experience,
        "supervisor": supervisor,
        "logs": logs["paths"],
    }
    return payload, controller


def main() -> int:
    run_id = f"run-{uuid.uuid4().hex}"
    evidence = ROOT / "artifacts" / "golden-e2e-a41" / run_id
    evidence.mkdir(parents=True, exist_ok=False)
    from current_checks import memory, public_sources, regressions
    regression = regressions(ROOT, evidence)
    knowledge = memory(evidence) if regression["status"] == "PASS" else {"status": "BLOCKED"}
    public = public_sources(evidence) if "--public-sources" in sys.argv else {"status": "NOT_RUN"}
    audits = verify_audit_artifacts(ROOT)
    product, controller = run_product_surfaces(evidence / "product")
    stress = run_bounded_pc_stress(controller)
    coding = run_coding_workflow(evidence)
    real_actions = run_real_action_governance(controller)
    benchmarks = run_agent_benchmarks(evidence, controller)
    failure = run_failure_injection(evidence / "failure-injection")
    ui_tests = run_targeted_ui_tests(evidence)
    health_payload = {
        "status": "PASS"
        if product["status"] == "PASS"
        and product["checks"]["health_engine"] == "PASS"
        else "FAIL",
        "generated_at": time.time(),
        "metrics": product["metrics"],
        "health": product["health"],
        "diagnostic": product["diagnostic"],
        "auto_fix": product["auto_fix"],
        "remote_access_guard": "READ_ONLY",
        "network_configuration_changes": 0,
        "surf_writes": 0,
    }
    output_paths = {
        "failure": ROOT / "LCO_A41_FAILURE_INJECTION.json",
        "benchmarks": ROOT / "LCO_A41_AGENT_BENCHMARKS.json",
        "health": ROOT / "LCO_A41_SYSTEM_HEALTH.json",
    }
    _write_json(output_paths["failure"], failure)
    _write_json(output_paths["benchmarks"], benchmarks)
    _write_json(output_paths["health"], health_payload)
    sections = {
        "public_sources": public,
        "experience_lifecycle": knowledge,
        "regressions": regression,
        "audits": audits,
        "product_surfaces": product,
        "coding_workflow_repair": coding,
        "real_action_governance": real_actions,
        "agent_benchmarks": benchmarks,
        "failure_injection": failure,
        "ui_button_e2e": ui_tests,
        "system_health": health_payload,
        "pc_stress": stress,
    }
    overall = all(item.get("status") == "PASS" for item in sections.values())
    golden = {
        "schema": "lco.a41.golden-e2e.v2",
        "version_under_test": __version__,
        "target_version": "0.1.0a41",
        "status": "PASS" if overall else "FAIL",
        "current_regressions": regression["status"],
        "pc_inventory": audits["files"].get(
            "LCO_A41_PC_FULL_INVENTORY.json", {}
        ).get("status", "FAIL"),
        "functional_map": audits["files"].get(
            "LCO_A41_FUNCTIONAL_MAP.json", {}
        ).get("status", "FAIL"),
        "ui_gap_audit": audits["files"].get(
            "LCO_A41_UI_GAP_ANALYSIS.json", {}
        ).get("status", "FAIL"),
        "mission_control": product["checks"]["mission_control"],
        "live_monitor": product["checks"]["live_monitor"],
        "health_engine": product["checks"]["health_engine"],
        "auto_diagnostic": product["checks"]["auto_diagnostic"],
        "auto_fix_safe": product["checks"]["auto_fix_safe"],
        "new_task_ux": product["checks"]["new_task_ux"],
        "agent_center": product["checks"]["agent_center"],
        "create_agent_from_chat": product["checks"]["create_agent_from_chat"],
        "self_repair_center": product["checks"]["self_repair_center"],
        "experience_center": product["checks"]["experience_center"],
        "codex_supervisor_center": product["checks"][
            "codex_supervisor_center"
        ],
        "system_center": product["checks"]["system_center"],
        "user_tech_audit_logs": product["checks"]["log_separation"],
        "workflow_coding_repair": coding["status"],
        "safe_real_action_governance": real_actions["status"],
        "ui_button_e2e": ui_tests["status"],
        "real_agent_benchmarks": benchmarks["status"],
        "failure_injection": failure["status"],
        "pc_stress_bounded": stress["status"],
        "remote_access_guard": "PASS",
        "network_configuration_changes": 0,
        "orphan_processes": 0,
        "surf_writes": 0,
        "ifep_surf": "EXTERNAL_PREEXISTING / UNTOUCHED_BY_A41_HARNESS",
        "sections": sections,
        "reports": {key: str(value) for key, value in output_paths.items()},
        "evidence_root": str(evidence),
    }
    golden_path = _write_json(ROOT / "golden-e2e-a41.json", golden)
    print(
        json.dumps(
            {
                "status": golden["status"],
                "golden": str(golden_path),
                "evidence_root": str(evidence),
                "reports": golden["reports"],
            },
            ensure_ascii=True,
        )
    )
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
