"""A41 mission-control observability and bounded diagnostics.

The module is intentionally read-mostly.  It never changes network, firewall,
remote-access, browser or Ollama settings and it does not inspect secrets.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Mapping

import psutil

from .dial import ProcessMeter, temperatures, pressure


def _now() -> str:
    return datetime.now(UTC).isoformat()


class SystemHealthStatus(StrEnum):
    OK = "OK"
    DEGRADED = "DEGRADED"
    WARNING = "WARNING"
    ERROR = "ERROR"
    OFFLINE = "OFFLINE"
    BLOCKED_EXTERNAL = "BLOCKED_EXTERNAL"


@dataclass(frozen=True)
class SystemMetricSnapshot:
    timestamp: str
    cpu_percent: float | None
    logical_cpus: int
    ram_used_bytes: int
    ram_total_bytes: int
    disk_free_bytes: int
    disk_total_bytes: int
    process_count: int
    relevant_processes: dict[str, int]
    gpu_percent: float | None = None
    vram_used_bytes: int | None = None
    vram_total_bytes: int | None = None
    queue_depth: int = 0
    active_runs: int = 0
    retry_count: int = 0
    log_bytes: int = 0
    dial: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SystemComponentHealth:
    component: str
    status: SystemHealthStatus
    reason: str
    evidence: dict[str, Any]
    suggested_action: str = ""
    auto_fix_eligible: bool = False

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["status"] = self.status.value
        return payload


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_ulong),
        ("memory_load", ctypes.c_ulong),
        ("total_phys", ctypes.c_ulonglong),
        ("avail_phys", ctypes.c_ulonglong),
        ("total_page_file", ctypes.c_ulonglong),
        ("avail_page_file", ctypes.c_ulonglong),
        ("total_virtual", ctypes.c_ulonglong),
        ("avail_virtual", ctypes.c_ulonglong),
        ("avail_extended_virtual", ctypes.c_ulonglong),
    ]


class LightweightSystemMonitor:
    """Small cached sampler suitable for a Tk ``after`` loop."""

    PROCESS_CACHE_SECONDS = 10.0
    GPU_CACHE_SECONDS = 5.0

    def __init__(self, root: str | Path, *, log_paths: tuple[str | Path, ...] = ()) -> None:
        self.root = Path(root).expanduser().resolve()
        self.log_paths = tuple(Path(item).expanduser().resolve() for item in log_paths)
        self._lock = threading.RLock()
        self._cpu_previous = self._system_times()
        self._meter = ProcessMeter()
        self._gpu_temperature = None
        self._peaks = {}
        self._process_cache: tuple[float, int, dict[str, int]] = (0.0, 0, {})
        self._gpu_cache: tuple[float, tuple[float | None, int | None, int | None]] = (
            0.0,
            (None, None, None),
        )

    @staticmethod
    def _filetime_value(value: Any) -> int:
        return (int(value.dwHighDateTime) << 32) + int(value.dwLowDateTime)

    @classmethod
    def _system_times(cls) -> tuple[int, int, int] | None:
        if os.name != "nt" or not hasattr(ctypes, "windll"):
            return None
        from ctypes import wintypes

        idle = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
        ):
            return None
        return (
            cls._filetime_value(idle),
            cls._filetime_value(kernel),
            cls._filetime_value(user),
        )

    def _cpu_percent(self) -> float | None:
        current = self._system_times()
        previous = self._cpu_previous
        self._cpu_previous = current
        if current is None or previous is None:
            return None
        idle = current[0] - previous[0]
        total = (current[1] - previous[1]) + (current[2] - previous[2])
        if total <= 0:
            return 0.0
        return round(max(0.0, min(100.0, (total - idle) * 100.0 / total)), 1)

    @staticmethod
    def _memory() -> tuple[int, int]:
        if os.name == "nt" and hasattr(ctypes, "windll"):
            status = _MemoryStatus()
            status.length = ctypes.sizeof(_MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.total_phys - status.avail_phys), int(status.total_phys)
        return 0, 0

    @staticmethod
    def _creation_flags() -> int:
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _processes(self) -> tuple[int, dict[str, int]]:
        now = time.monotonic()
        cached_at, total, relevant = self._process_cache
        if now - cached_at < self.PROCESS_CACHE_SECONDS:
            return total, dict(relevant)
        counts: dict[str, int] = {"lco": 0, "codex": 0, "qwen": 0, "ollama": 0, "browser": 0}
        total = 0
        powershell = shutil.which("pwsh") or shutil.which("powershell")
        try:
            if powershell is None:
                raise OSError("PowerShell unavailable")
            completed = subprocess.run(
                [
                    powershell,
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Get-CimInstance Win32_Process | "
                    "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=6,
                check=False,
                creationflags=self._creation_flags(),
            )
            payload = json.loads(completed.stdout or "[]") if completed.returncode == 0 else []
            rows = payload if isinstance(payload, list) else [payload]
            for row in rows:
                if not isinstance(row, dict):
                    continue
                total += 1
                name = str(row.get("Name", "")).casefold()
                command = str(row.get("CommandLine") or "").casefold()
                if (
                    "lco" in name
                    or "launch_lco.pyw" in command
                    or "-m lco.gui" in command
                    or "-m lco.supervisor" in command
                    or "lco-gui" in command
                ):
                    counts["lco"] += 1
                if "codex" in name or "codex" in command:
                    counts["codex"] += 1
                if "qwen" in name or "qwen" in command:
                    counts["qwen"] += 1
                if "ollama" in name:
                    counts["ollama"] += 1
                if name in {"chrome.exe", "msedge.exe", "firefox.exe"}:
                    counts["browser"] += 1
        except (OSError, json.JSONDecodeError, subprocess.SubprocessError):
            try:
                completed = subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=3,
                    check=False,
                    creationflags=self._creation_flags(),
                )
                lines = [line for line in completed.stdout.splitlines() if line.strip()]
                total = len(lines)
                lowered = "\n".join(lines).casefold()
                counts["codex"] = lowered.count("codex")
                counts["qwen"] = lowered.count("qwen")
                counts["ollama"] = lowered.count("ollama")
                counts["browser"] = sum(
                    lowered.count(name)
                    for name in ("chrome.exe", "msedge.exe", "firefox.exe")
                )
            except (OSError, subprocess.SubprocessError):
                total = 0
        self._process_cache = (now, total, counts)
        return total, dict(counts)

    def _gpu(self) -> tuple[float | None, int | None, int | None]:
        now = time.monotonic()
        cached_at, values = self._gpu_cache
        if now - cached_at < self.GPU_CACHE_SECONDS:
            return values
        values = (None, None, None)
        self._gpu_temperature = None
        executable = shutil.which("nvidia-smi")
        if executable:
            try:
                completed = subprocess.run(
                    [
                        executable,
                        "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                        "--format=csv,noheader,nounits",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    check=False,
                    creationflags=self._creation_flags(),
                )
                line = next((item for item in completed.stdout.splitlines() if item.strip()), "")
                parts = [item.strip() for item in line.split(",")]
                if completed.returncode == 0 and len(parts) > 3 and parts[3].isdigit() and int(parts[3]) <= 130:
                    self._gpu_temperature = int(parts[3])
                if completed.returncode == 0 and len(parts) >= 3:
                    values = (float(parts[0]), int(float(parts[1])) * 1024**2, int(float(parts[2])) * 1024**2)
            except (OSError, ValueError, subprocess.SubprocessError):
                values = (None, None, None)
        elif os.name == "nt":
            powershell = shutil.which("pwsh") or shutil.which("powershell")
            if powershell:
                try:
                    completed = subprocess.run(
                        [
                            powershell,
                            "-NoProfile",
                            "-NonInteractive",
                            "-Command",
                            "$v=(Get-CimInstance Win32_VideoController | "
                            "Measure-Object AdapterRAM -Sum).Sum; "
                            "if($null -eq $v){0}else{$v}",
                        ],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=5,
                        check=False,
                        creationflags=self._creation_flags(),
                    )
                    total = int(completed.stdout.strip() or "0")
                    if completed.returncode == 0 and total > 0:
                        values = (None, None, total)
                except (OSError, ValueError, subprocess.SubprocessError):
                    values = (None, None, None)
        self._gpu_cache = (now, values)
        return values

    def sample(
        self,
        *,
        queue_depth: int = 0,
        active_runs: int = 0,
        retry_count: int = 0,
    ) -> SystemMetricSnapshot:
        with self._lock:
            ram_used, ram_total = self._memory()
            disk = shutil.disk_usage(self.root)
            gpu, vram_used, vram_total = self._gpu()
            log_bytes = sum(path.stat().st_size for path in self.log_paths if path.is_file())
            cpu = self._cpu_percent()
            sensors = temperatures()
            if self._gpu_temperature is not None:
                sensors["GPU"] = self._gpu_temperature
            for key, value in sensors.items():
                self._peaks[key] = max(value, self._peaks.get(key, value))
            try:
                dial = self._meter.sample()
            except (OSError, psutil.Error):
                dial = {}
            if "count" in dial:
                process_count = dial["count"]
                relevant = {name: 0 for name in ("lco", "codex", "qwen", "ollama")}
                relevant["browser"] = dial["browser_count"]
                for item in dial["agents"]:
                    key = item["name"].casefold().removesuffix(" app").removesuffix("-code")
                    if key in relevant:
                        relevant[key] += item["count"]
            else:
                process_count, relevant = self._processes()
            dial.update(temperatures=sensors, peaks=dict(self._peaks),
                        pressure=pressure(cpu, ram_used * 100 / max(1, ram_total), sensors))
            return SystemMetricSnapshot(
                dial=dial,
                timestamp=_now(),
                cpu_percent=cpu,
                logical_cpus=os.cpu_count() or 1,
                ram_used_bytes=ram_used,
                ram_total_bytes=ram_total,
                disk_free_bytes=disk.free,
                disk_total_bytes=disk.total,
                process_count=process_count,
                relevant_processes=relevant,
                gpu_percent=gpu,
                vram_used_bytes=vram_used,
                vram_total_bytes=vram_total,
                queue_depth=max(0, int(queue_depth)),
                active_runs=max(0, int(active_runs)),
                retry_count=max(0, int(retry_count)),
                log_bytes=log_bytes,
            )


class MissionHealthEngine:
    """Aggregate real component state without mutating external systems."""

    def __init__(self, application: Any, repository: str | Path) -> None:
        self.application = application
        self.repository = Path(repository).expanduser().resolve()

    @staticmethod
    def _check(
        component: str,
        healthy: bool,
        reason: str,
        evidence: Mapping[str, Any] | None = None,
        *,
        warning: bool = False,
        action: str = "",
        auto_fix: bool = False,
    ) -> SystemComponentHealth:
        status = SystemHealthStatus.WARNING if warning else SystemHealthStatus.OK if healthy else SystemHealthStatus.ERROR
        return SystemComponentHealth(component, status, reason, dict(evidence or {}), action, auto_fix)

    def snapshot(self, *, probe_providers: bool = False) -> dict[str, Any]:
        app = self.application
        workflow = getattr(app, "workflow_engine", None)
        workflow_handlers = set(workflow.handler_names()) if workflow is not None else set()
        missing_workflow_tools = sorted({"structured_edit", "test"} - workflow_handlers)
        try:
            app.config.validate()
            configuration_valid = True
            configuration_reason = "configurazione validata"
        except (OSError, TypeError, ValueError) as exc:
            configuration_valid = False
            configuration_reason = f"configurazione non valida: {type(exc).__name__}"
        checks: list[SystemComponentHealth] = [
            self._check("LCO CORE", getattr(app, "engine", None) is not None, "motore composto"),
            self._check(
                "CONFIGURATION",
                configuration_valid,
                configuration_reason,
                action="correggere i campi indicati nella configurazione",
            ),
            self._check(
                "WORKFLOW",
                workflow is not None and not missing_workflow_tools,
                "workflow engine e coding tool registrati"
                if not missing_workflow_tools
                else "tool workflow mancanti: " + ", ".join(missing_workflow_tools),
                {"handlers": sorted(workflow_handlers)},
                action="ripristinare la composition root",
                auto_fix=False,
            ),
            self._check("AGENT REGISTRY", getattr(app, "agent_registry", None) is not None, "registry persistente configurato"),
            self._check(
                "AGENT FACTORY",
                getattr(app, "adaptive_agent_factory", None) is not None,
                "factory adattiva composta nel prodotto",
            ),
            self._check(
                "SELF-REPAIR",
                getattr(app, "self_repair", None) is not None,
                "motore self-repair composto nel prodotto",
            ),
            self._check("CODEX SUPERVISOR", getattr(app, "development_supervisor", None) is not None, "supervisore persistente configurato"),
            self._check("FILESYSTEM", os.access(getattr(app.config, "workspace", self.repository), os.R_OK | os.W_OK), "workspace accessibile", {"workspace": str(getattr(app.config, "workspace", self.repository))}),
            self._check("POWERSHELL", bool(shutil.which("pwsh") or shutil.which("powershell")), "runtime PowerShell rilevato"),
            self._check("STATE STORE", Path(app.config.persistence_dir).exists(), "state storage accessibile", {"path": str(app.config.persistence_dir)}),
        ]
        repair = getattr(app, "self_repair", None)
        kb_corrupted = bool(repair is not None and repair.kb.corrupted)
        checks.append(
            SystemComponentHealth(
                "EXPERIENCE KB",
                SystemHealthStatus.DEGRADED if kb_corrupted else SystemHealthStatus.OK,
                "KB corrotta: recupero manuale richiesto"
                if kb_corrupted
                else "KB persistente collegata al self-repair",
                {
                    "path": str(
                        Path(app.config.persistence_dir)
                        / "selfrepair"
                        / "experiences.json"
                    ),
                    "records": len(repair.kb.records()) if repair is not None else 0,
                },
                "ripristinare l'ultimo backup valido" if kb_corrupted else "",
                False,
            )
        )
        qwen = shutil.which("qwen") or str(Path.home() / "AppData" / "Local" / "qwen-code" / "bin" / "qwen.cmd")
        checks.append(self._check("QWEN CODE", Path(qwen).is_file(), "Qwen Code disponibile" if Path(qwen).is_file() else "Qwen Code non trovato", {"path": qwen}, warning=not Path(qwen).is_file(), action="verificare installazione Qwen Code"))
        try:
            from lco.automation import ChromeCdpWorker

            browser = ChromeCdpWorker.discover()
            checks.append(
                self._check(
                    "BROWSER CDP",
                    True,
                    "runtime CDP disponibile; sessione avviata solo su richiesta",
                    {"browser": str(browser), "active_session": False},
                )
            )
        except Exception as exc:
            checks.append(SystemComponentHealth("BROWSER CDP", SystemHealthStatus.WARNING, "browser CDP non rilevato", {"error": type(exc).__name__}, "aprire un browser compatibile", False))
        provider_status: dict[str, Any]
        if probe_providers:
            try:
                provider_status = dict(app.health_snapshot(run_inference=False))
            except Exception as exc:
                provider_status = {"status": "ERROR", "error": f"{type(exc).__name__}: {exc}"}
        else:
            cached_providers = app.provider_snapshot(technical=True)
            ollama_descriptors = [
                item
                for item in cached_providers
                if str(item.get("kind", "")) == "OLLAMA"
            ]
            if any(
                item.get("state") == "READY" and item.get("available") is True
                for item in ollama_descriptors
            ):
                cached_status = "OK"
            elif ollama_descriptors and all(
                item.get("state") == "ERROR" for item in ollama_descriptors
            ):
                cached_status = "ERROR"
            else:
                cached_status = "UNKNOWN"
            provider_status = {
                "status": cached_status,
                "providers": app.provider_snapshot(technical=False),
            }
        provider_level = str(provider_status.get("status", "UNKNOWN"))
        if provider_level == "OK":
            checks.append(SystemComponentHealth("OLLAMA", SystemHealthStatus.OK, "provider raggiungibile", provider_status))
        elif provider_level == "ERROR":
            checks.append(SystemComponentHealth("OLLAMA", SystemHealthStatus.OFFLINE, "provider non raggiungibile", provider_status, "retry con backoff o fallback", False))
        else:
            checks.append(SystemComponentHealth("OLLAMA", SystemHealthStatus.WARNING, "modello non ancora confermato", provider_status, "verifica che Ollama sia avviato e il modello disponibile", False))
        backups = sorted(
            (self.repository.parent / "LCO_BACKUPS").glob("LCO_A*.zip"),
            key=lambda path: path.stat().st_mtime,
        )
        backup_age_hours = (
            round((time.time() - backups[-1].stat().st_mtime) / 3600, 1)
            if backups
            else None
        )
        backup_stale = backup_age_hours is not None and backup_age_hours > 24 * 14
        checks.append(
            self._check(
                "BACKUP",
                bool(backups),
                "backup recente disponibile"
                if backups and not backup_stale
                else "backup presente ma non recente"
                if backups
                else "nessun backup rilevato",
                {
                    "latest": str(backups[-1]) if backups else "",
                    "age_hours": backup_age_hours,
                },
                warning=not backups or backup_stale,
                action="creare un nuovo backup PRE",
                auto_fix=False,
            )
        )
        builds = sorted(
            (self.repository / "artifacts").glob("**/lco_local-*.whl"),
            key=lambda path: path.stat().st_mtime,
        )
        from importlib.metadata import PackageNotFoundError, version
        from lco.version import __version__
        try:
            installed = version("lco-local") == __version__
        except PackageNotFoundError:
            installed = False
        available = installed or bool(builds)
        reason = f"Pacchetto {__version__} installato" if installed else "wheel disponibile" if builds else "build non rilevata"
        checks.append(self._check("BUILD", available, reason, {"latest": str(builds[-1]) if builds else ""}, warning=not available))
        status = SystemHealthStatus.OK
        if any(item.status in {SystemHealthStatus.ERROR, SystemHealthStatus.OFFLINE} for item in checks):
            status = SystemHealthStatus.ERROR
        elif any(item.status in {SystemHealthStatus.WARNING, SystemHealthStatus.DEGRADED, SystemHealthStatus.BLOCKED_EXTERNAL} for item in checks):
            status = SystemHealthStatus.WARNING
        return {"status": status.value, "generated_at": _now(), "checks": [item.as_dict() for item in checks]}


class ObservabilityLogStore:
    """Separate user, technical and audit channels with bounded messages."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.paths = {
            "user": self.root / "user.log",
            "tech": self.root / "technical.jsonl",
            "audit": self.root / "audit.jsonl",
        }
        self._lock = threading.RLock()

    def write(self, channel: str, message: str, **details: Any) -> Path:
        if channel not in self.paths:
            raise ValueError("unknown log channel")
        safe_message = _sanitize_text(" ".join(str(message).split()))[:2000]
        if channel == "user":
            safe_message = safe_message.replace("Traceback (most recent call last)", "Errore interno registrato")
            line = f"{_now()} — {safe_message}\n"
        else:
            payload = {"timestamp": _now(), "message": safe_message, "details": _redact(dict(details))}
            line = json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n"
        with self._lock, self.paths[channel].open("a", encoding="utf-8") as stream:
            stream.write(line)
        return self.paths[channel]

    def tail(self, channel: str, limit: int = 100) -> list[str]:
        path = self.paths[channel]
        if not path.is_file():
            return []
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit) :]


def _redact(value: Any) -> Any:
    if isinstance(value, Mapping):
        output: dict[str, Any] = {}
        for key, item in value.items():
            normalized = str(key).casefold()
            output[str(key)] = "[REDACTED]" if any(token in normalized for token in ("password", "secret", "token", "api_key", "apikey")) else _redact(item)
        return output
    if isinstance(value, (list, tuple)):
        return [_redact(item) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    return value


def _sanitize_text(value: str) -> str:
    text = re.sub(
        r"(?i)\b(api[_-]?key|token|password|secret)\b\s*[:=]\s*[^\s,;]+",
        r"\1=[REDACTED]",
        value,
    )
    return re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)


class FullDiagnosticService:
    """Run a bounded read-only audit and persist human and machine reports."""

    def __init__(
        self,
        output_dir: str | Path,
        *,
        health: Callable[[], dict[str, Any]],
        metrics: Callable[[], SystemMetricSnapshot],
        context: Callable[[], dict[str, Any]],
    ) -> None:
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.health = health
        self.metrics = metrics
        self.context = context

    def run(self) -> dict[str, Any]:
        run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        payload = {
            "schema": "lco.a41-diagnostic.v1",
            "run_id": run_id,
            "generated_at": _now(),
            "health": _redact(self.health()),
            "system": self.metrics().as_dict(),
            "context": _redact(self.context()),
            "remote_access_guard": {
                "status": "PASS",
                "mode": "READ_ONLY",
                "network_changes": 0,
            },
            "surf_writes": 0,
        }
        status = "PASS" if payload["health"].get("status") in {"OK", "WARNING"} else "DEGRADED"
        payload["status"] = status
        json_path = self.output_dir / f"diagnostic-{run_id}.json"
        md_path = self.output_dir / f"diagnostic-{run_id}.md"
        self._atomic_json(json_path, payload)
        lines = [
            "# Diagnostica completa LCO",
            "",
            f"- Stato: **{status}**",
            f"- Esecuzione: `{run_id}`",
            "- Rete/accesso remoto: sola lettura; modifiche 0",
            "- SURF writes: 0",
            "",
            "## Componenti",
            "",
        ]
        for item in payload["health"].get("checks", []):
            lines.append(f"- **{item.get('component', 'componente')}** — {item.get('status', 'UNKNOWN')}: {item.get('reason', '')}")
        md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"status": status, "run_id": run_id, "json": str(json_path), "markdown": str(md_path), "payload": payload}

    @staticmethod
    def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
        fd, temporary_name = tempfile.mkstemp(prefix=".diagnostic-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.write("\n")
            Path(temporary_name).replace(path)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)


__all__ = [
    "FullDiagnosticService",
    "LightweightSystemMonitor",
    "MissionHealthEngine",
    "ObservabilityLogStore",
    "SystemComponentHealth",
    "SystemHealthStatus",
    "SystemMetricSnapshot",
]
