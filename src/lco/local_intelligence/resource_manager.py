"""Safe hardware and authorized local-provider discovery."""
from __future__ import annotations

import ctypes
import json
import os
import platform
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from urllib.error import URLError
from urllib.request import Request, urlopen

from .models import (
    AuthorizedNodeProfile,
    GPUProfile,
    HardwareProfile,
    LocalModelProfile,
    LocalTaskKind,
    OllamaRuntimeOptions,
    OperationalProfile,
    TaskResourceDemand,
)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _atomic_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
    )
    os.replace(temporary, path)


def select_operational_profile(
    request: str, default: OperationalProfile = OperationalProfile.BALANCED
) -> OperationalProfile:
    normalized = request.casefold()
    maximum_markers = (
        "usa il massimo",
        "qualità massima",
        "qualita massima",
        "lavora in profondità",
        "lavora in profondita",
        "non fermarti alla soluzione semplice",
        "continua finché è completo",
        "continua finche e completo",
        "sfrutta tutto il computer",
        "continua fino al risultato",
        "non fermarti finché non funziona",
        "lavora autonomamente",
    )
    if any(marker in normalized for marker in maximum_markers):
        return OperationalProfile.MAXIMUM_QUALITY
    return default


@dataclass(frozen=True)
class ResourceManagerConfig:
    state_path: Path = Path(".lco-state/local-intelligence/hardware-profile.json")
    ollama_endpoint: str = "http://localhost:11434"
    authorized_nodes: tuple[tuple[str, str], ...] = ()
    disk_probe_enabled: bool = True
    probe_timeout_seconds: float = 4.0
    reserve_threads: int = 2
    reserve_ram_bytes: int = 3 * 1024**3


class LocalIntelligenceResourceManager:
    """Detect resources without credentials, elevation, or network scanning."""

    SCHEMA_VERSION = "lco.hardware-profile.v1"

    def __init__(self, config: ResourceManagerConfig | None = None) -> None:
        self.config = config or ResourceManagerConfig()

    def refresh(self, *, task_demand: TaskResourceDemand | None = None) -> HardwareProfile:
        memory_total, memory_available = self._memory()
        disk = shutil.disk_usage(Path.cwd().anchor or ".")
        warnings: list[str] = []
        gpus = self._gpus(warnings)
        ollama_version, latency, models, available = self._ollama(warnings)
        ollama_backend, ollama_size_vram, ollama_loaded_model = getattr(
            self, "_last_ollama_backend", ("UNKNOWN", 0, "")
        )
        nodes = self._authorized_nodes(warnings)
        logical = os.cpu_count() or 1
        physical, cpu_name = self._cpu()
        pressure = (
            round((1 - memory_available / memory_total) * 100, 2)
            if memory_total and memory_available is not None
            else None
        )
        disk_read, disk_write = self._disk_probe() if self.config.disk_probe_enabled else (None, None)
        workers = self.recommended_workers(
            logical,
            memory_available,
            gpus,
            task_demand or TaskResourceDemand(),
        )
        profile = HardwareProfile(
            schema_version=self.SCHEMA_VERSION,
            captured_at=_utc_now(),
            platform=platform.platform(),
            cpu_name=cpu_name,
            physical_cores=physical,
            logical_threads=logical,
            cpu_load_percent=self._cpu_load(),
            ram_total_bytes=memory_total,
            ram_available_bytes=memory_available,
            memory_pressure_percent=pressure,
            disk_total_bytes=disk.total,
            disk_free_bytes=disk.free,
            disk_read_mbps=disk_read,
            disk_write_mbps=disk_write,
            gpus=gpus,
            ollama_version=ollama_version,
            ollama_available=available,
            ollama_latency_ms=latency,
            models=models,
            nodes=nodes,
            recommended_workers=workers,
            warnings=tuple(warnings),
            ollama_backend=ollama_backend,
            ollama_size_vram_bytes=ollama_size_vram,
            ollama_loaded_model=ollama_loaded_model,
        )
        _atomic_json(self.config.state_path, profile.as_dict())
        return profile

    def load(self) -> HardwareProfile | None:
        try:
            raw = json.loads(self.config.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        try:
            return HardwareProfile(
                schema_version=str(raw["schema_version"]),
                captured_at=str(raw["captured_at"]),
                platform=str(raw["platform"]),
                cpu_name=str(raw.get("cpu_name", "")),
                physical_cores=raw.get("physical_cores"),
                logical_threads=int(raw["logical_threads"]),
                cpu_load_percent=raw.get("cpu_load_percent"),
                ram_total_bytes=raw.get("ram_total_bytes"),
                ram_available_bytes=raw.get("ram_available_bytes"),
                memory_pressure_percent=raw.get("memory_pressure_percent"),
                disk_total_bytes=int(raw["disk_total_bytes"]),
                disk_free_bytes=int(raw["disk_free_bytes"]),
                disk_read_mbps=raw.get("disk_read_mbps"),
                disk_write_mbps=raw.get("disk_write_mbps"),
                gpus=tuple(GPUProfile(**item) for item in raw.get("gpus", ())),
                ollama_version=str(raw.get("ollama_version", "")),
                ollama_available=bool(raw.get("ollama_available", False)),
                ollama_latency_ms=raw.get("ollama_latency_ms"),
                models=tuple(
                    LocalModelProfile(
                        **{
                            **item,
                            "capabilities": tuple(item.get("capabilities", ())),
                        }
                    )
                    for item in raw.get("models", ())
                ),
                nodes=tuple(
                    AuthorizedNodeProfile(
                        **{
                            **item,
                            "capabilities": tuple(item.get("capabilities", ())),
                        }
                    )
                    for item in raw.get("nodes", ())
                ),
                recommended_workers=int(raw.get("recommended_workers", 1)),
                warnings=tuple(raw.get("warnings", ())),
                ollama_backend=str(raw.get("ollama_backend", "UNKNOWN")),
                ollama_size_vram_bytes=int(raw.get("ollama_size_vram_bytes", 0)),
                ollama_loaded_model=str(raw.get("ollama_loaded_model", "")),
            )
        except (KeyError, TypeError, ValueError):
            return None

    def runtime_options(
        self,
        profile: HardwareProfile,
        demand: TaskResourceDemand,
        operational_profile: OperationalProfile,
        *,
        reproducible: bool = False,
    ) -> OllamaRuntimeOptions:
        demand.validate()
        available_ram = profile.ram_available_bytes or 4 * 1024**3
        total_vram = max(
            (gpu.vram_total_bytes or 0 for gpu in profile.gpus), default=0
        )
        base_context = {
            OperationalProfile.ECO: 4096,
            OperationalProfile.BALANCED: 8192,
            OperationalProfile.PERFORMANCE: 12288,
            OperationalProfile.MAXIMUM_QUALITY: 16384,
            OperationalProfile.AUTONOMOUS_NIGHT: 16384,
        }[operational_profile]
        requested_context = max(4096, min(32768, demand.input_characters // 3 + 2048))
        num_ctx = min(base_context, requested_context)
        if not profile.gpus:
            num_ctx = min(num_ctx, 8192)
        if available_ram < 5 * 1024**3:
            num_ctx = min(num_ctx, 4096)
        batch = 128
        if total_vram >= 12 * 1024**3:
            batch = 512
        elif total_vram >= 7 * 1024**3:
            batch = 256
        if profile.memory_pressure_percent and profile.memory_pressure_percent > 80:
            batch = min(batch, 64)
        quality_multiplier = {
            OperationalProfile.ECO: 0.6,
            OperationalProfile.BALANCED: 1.0,
            OperationalProfile.PERFORMANCE: 1.25,
            OperationalProfile.MAXIMUM_QUALITY: 2.0,
            OperationalProfile.AUTONOMOUS_NIGHT: 2.25,
        }[operational_profile]
        predicted = max(256, int(demand.expected_output_tokens * quality_multiplier))
        temperature = 0.05 if demand.structured_output else 0.15
        if demand.task_kind is LocalTaskKind.CLASSIFICATION:
            temperature = 0.0
        timeout = 60.0 + demand.complexity * 45.0 * quality_multiplier
        if not profile.gpus:
            timeout = min(timeout, 240.0)
        threads = max(1, min(profile.logical_threads - self.config.reserve_threads, profile.logical_threads))
        workers = min(profile.recommended_workers, 2 if total_vram else profile.recommended_workers)
        return OllamaRuntimeOptions(
            num_ctx=num_ctx,
            num_predict=min(predicted, 8192),
            num_thread=threads,
            num_batch=batch,
            num_gpu=-1 if total_vram else 0,
            temperature=temperature,
            top_p=0.9,
            top_k=30,
            repeat_penalty=1.1,
            seed=7 if reproducible else None,
            keep_alive="30m" if operational_profile in {OperationalProfile.PERFORMANCE, OperationalProfile.MAXIMUM_QUALITY, OperationalProfile.AUTONOMOUS_NIGHT} else "5m",
            timeout_seconds=min(timeout, 1800.0),
            parallel_workers=max(1, workers),
            structured_output=demand.structured_output,
        )

    def recovery_adjustment(
        self,
        options: OllamaRuntimeOptions,
        error: str,
    ) -> tuple[OllamaRuntimeOptions, tuple[str, ...]]:
        """Return a bounded recovery plan without losing task state."""
        normalized = error.casefold()
        actions: list[str] = ["save_checkpoint"]
        values = options.as_dict()
        if any(marker in normalized for marker in ("vram", "cuda", "out of memory")):
            values["num_batch"] = max(16, options.num_batch // 2)
            values["parallel_workers"] = 1
            values["num_gpu"] = 0
            actions.extend(("reduce_batch", "reduce_parallelism", "cpu_offload"))
        elif any(marker in normalized for marker in ("context", "token limit")):
            values["num_ctx"] = max(2048, options.num_ctx // 2)
            values["num_predict"] = max(256, options.num_predict // 2)
            actions.extend(("compact_context", "split_task"))
        elif "timeout" in normalized or "timed out" in normalized:
            values["parallel_workers"] = 1
            values["timeout_seconds"] = min(1800.0, options.timeout_seconds * 1.5)
            actions.extend(("reduce_parallelism", "bounded_retry"))
        else:
            actions.append("provider_substitution")
        return OllamaRuntimeOptions(**values), tuple(actions)

    def recommended_workers(
        self,
        logical_threads: int,
        available_ram: int | None,
        gpus: tuple[GPUProfile, ...],
        demand: TaskResourceDemand,
    ) -> int:
        cpu_limit = max(1, logical_threads - self.config.reserve_threads)
        ram_limit = max(
            1,
            ((available_ram or self.config.reserve_ram_bytes) - self.config.reserve_ram_bytes)
            // (768 * 1024**2),
        )
        workers = min(cpu_limit, int(ram_limit), 8)
        if demand.task_kind in {LocalTaskKind.VISION, LocalTaskKind.GENERAL, LocalTaskKind.CODING} and gpus:
            workers = min(workers, 2)
        return max(1, workers)

    @staticmethod
    def _memory() -> tuple[int | None, int | None]:
        if os.name != "nt":
            try:
                sysconf = getattr(os, "sysconf")
                page = sysconf("SC_PAGE_SIZE")
                return (
                    int(sysconf("SC_PHYS_PAGES") * page),
                    int(sysconf("SC_AVPHYS_PAGES") * page),
                )
            except (AttributeError, OSError, ValueError):
                return None, None

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_ulong),
                ("memory_load", ctypes.c_ulong),
                ("total", ctypes.c_ulonglong),
                ("available", ctypes.c_ulonglong),
                ("pagefile_total", ctypes.c_ulonglong),
                ("pagefile_available", ctypes.c_ulonglong),
                ("virtual_total", ctypes.c_ulonglong),
                ("virtual_available", ctypes.c_ulonglong),
                ("extended_virtual_available", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return int(status.total), int(status.available)
        return None, None

    def _cpu(self) -> tuple[int | None, str]:
        if os.name != "nt":
            return None, platform.processor() or "unknown"
        script = (
            "Get-CimInstance Win32_Processor | "
            "Select-Object -First 1 Name,NumberOfCores | ConvertTo-Json -Compress"
        )
        payload = self._run(("powershell.exe", "-NoProfile", "-Command", script))
        try:
            item = json.loads(payload)
            return int(item["NumberOfCores"]), str(item["Name"])
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            return None, platform.processor() or "unknown"

    def _cpu_load(self) -> float | None:
        if os.name == "nt":
            output = self._run(
                (
                    "powershell.exe",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Processor | "
                    "Measure-Object LoadPercentage -Average).Average",
                )
            )
            try:
                return round(float(output), 2)
            except ValueError:
                return None
        if hasattr(os, "getloadavg"):
            try:
                return round(min(100.0, os.getloadavg()[0] * 100 / (os.cpu_count() or 1)), 2)
            except OSError:
                return None
        return None

    def _gpus(self, warnings: list[str]) -> tuple[GPUProfile, ...]:
        query = (
            "name,memory.total,memory.free,memory.used,driver_version,"
            "temperature.gpu,utilization.gpu"
        )
        output = self._run(
            (
                "nvidia-smi",
                f"--query-gpu={query}",
                "--format=csv,noheader,nounits",
            )
        )
        profiles: list[GPUProfile] = []
        for line in output.splitlines():
            values = [item.strip() for item in line.split(",")]
            if len(values) != 7:
                continue
            try:
                profiles.append(
                    GPUProfile(
                        name=values[0],
                        driver=values[4],
                        cuda_supported=True,
                        vram_total_bytes=int(float(values[1])) * 1024**2,
                        vram_free_bytes=int(float(values[2])) * 1024**2,
                        vram_used_bytes=int(float(values[3])) * 1024**2,
                        temperature_celsius=float(values[5]),
                        utilization_percent=float(values[6]),
                        source="nvidia-smi",
                    )
                )
            except ValueError:
                continue
        if not profiles:
            profiles.extend(self._windows_gpus())
            if profiles:
                warnings.append(
                    "NVIDIA telemetry unavailable; Windows display adapters inventoried"
                )
            else:
                warnings.append("GPU metrics unavailable without changing privileges")
        return tuple(profiles)

    def _windows_gpus(self) -> tuple[GPUProfile, ...]:
        if os.name != "nt":
            return ()
        script = (
            "Get-CimInstance Win32_VideoController | "
            "Select-Object Name,DriverVersion,AdapterRAM | ConvertTo-Json -Compress"
        )
        payload = self._run(("powershell.exe", "-NoProfile", "-Command", script))
        try:
            raw = json.loads(payload)
        except json.JSONDecodeError:
            return ()
        items = raw if isinstance(raw, list) else [raw]
        return tuple(
            GPUProfile(
                name=str(item.get("Name", "unknown")),
                driver=str(item.get("DriverVersion", "")),
                vram_total_bytes=(
                    int(item["AdapterRAM"])
                    if isinstance(item.get("AdapterRAM"), int)
                    else None
                ),
                source="windows-cim",
            )
            for item in items
            if isinstance(item, dict) and item.get("Name")
        )

    def _ollama(
        self, warnings: list[str]
    ) -> tuple[str, float | None, tuple[LocalModelProfile, ...], bool]:
        endpoint = self.config.ollama_endpoint.rstrip("/")
        started = time.perf_counter()
        try:
            version_payload = self._http_json(endpoint + "/api/version")
            tags = self._http_json(endpoint + "/api/tags")
            try:
                running = self._http_json(endpoint + "/api/ps")
            except (OSError, ValueError):
                running = {}
            running_models = running.get("models", ())
            if not isinstance(running_models, (list, tuple)):
                running_models = ()
            loaded = {
                str(item.get("name", ""))
                for item in running_models
                if isinstance(item, dict)
            }
            first_running = next(
                (item for item in running_models if isinstance(item, dict)), None
            )
            size_vram = (
                int(first_running.get("size_vram", 0) or 0)
                if isinstance(first_running, dict)
                else 0
            )
            self._last_ollama_backend = (
                "GPU" if size_vram > 0 else ("CPU" if first_running else "UNKNOWN"),
                size_vram,
                str(first_running.get("name", ""))
                if isinstance(first_running, dict)
                else "",
            )
            raw_models = tags.get("models", ())
            if not isinstance(raw_models, (list, tuple)):
                raw_models = ()
            models = tuple(
                self._model_profile(cast(dict[str, object], item), loaded)
                for item in raw_models
                if isinstance(item, dict) and item.get("name")
            )
            return (
                str(version_payload.get("version", "")),
                round((time.perf_counter() - started) * 1000, 2),
                models,
                True,
            )
        except (OSError, ValueError, json.JSONDecodeError, URLError) as exc:
            warnings.append(f"Ollama unavailable: {type(exc).__name__}")
            return "", None, (), False

    @staticmethod
    def _model_profile(
        item: dict[str, object], loaded: set[str]
    ) -> LocalModelProfile:
        details = (
            cast(dict[str, object], item.get("details"))
            if isinstance(item.get("details"), dict)
            else {}
        )
        name = str(item["name"])
        lowered = name.casefold()
        capabilities = ["chat", "json"]
        if "coder" in lowered or "code" in lowered:
            capabilities.append("coding")
        if "vision" in lowered or "llava" in lowered or "gemma3" in lowered:
            capabilities.append("vision")
        return LocalModelProfile(
            name=name,
            size_bytes=cast(int, item.get("size"))
            if isinstance(item.get("size"), int)
            else None,
            parameter_size=str(details.get("parameter_size", "")),
            quantization=str(details.get("quantization_level", "")),
            family=str(details.get("family", "")),
            capabilities=tuple(capabilities),
            loaded=name in loaded,
        )

    def _authorized_nodes(
        self, warnings: list[str]
    ) -> tuple[AuthorizedNodeProfile, ...]:
        nodes: list[AuthorizedNodeProfile] = []
        for node_id, endpoint in self.config.authorized_nodes:
            started = time.perf_counter()
            try:
                payload = self._http_json(endpoint.rstrip("/") + "/api/tags")
                raw_models = payload.get("models", ())
                if not isinstance(raw_models, (list, tuple)):
                    raw_models = ()
                models = tuple(
                    str(item["name"])
                    for item in raw_models
                    if isinstance(item, dict) and item.get("name")
                )
                nodes.append(
                    AuthorizedNodeProfile(
                        node_id,
                        endpoint,
                        True,
                        True,
                        round((time.perf_counter() - started) * 1000, 2),
                        ("ollama-inference", *(f"model:{item}" for item in models)),
                        endpoint.startswith("https://"),
                    )
                )
            except (OSError, ValueError, json.JSONDecodeError):
                warnings.append(f"authorized node unavailable: {node_id}")
                nodes.append(
                    AuthorizedNodeProfile(
                        node_id,
                        endpoint,
                        True,
                        False,
                        last_error="health check failed",
                        tls=endpoint.startswith("https://"),
                    )
                )
        return tuple(nodes)

    def _http_json(self, url: str) -> dict[str, object]:
        request = Request(url, method="GET")
        with urlopen(request, timeout=self.config.probe_timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("provider returned non-object JSON")
        return payload

    def _run(self, command: tuple[str, ...]) -> str:
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.config.probe_timeout_seconds,
                check=False,
                creationflags=(
                    subprocess.CREATE_NO_WINDOW
                    if os.name == "nt"
                    else 0
                ),
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return completed.stdout.strip() if completed.returncode == 0 else ""

    @staticmethod
    def _disk_probe() -> tuple[float | None, float | None]:
        data = b"0" * (4 * 1024**2)
        started = time.perf_counter()
        try:
            with tempfile.NamedTemporaryFile(delete=True) as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
                write_seconds = max(time.perf_counter() - started, 0.0001)
                handle.seek(0)
                read_started = time.perf_counter()
                handle.read()
                read_seconds = max(time.perf_counter() - read_started, 0.0001)
            return (
                round(4 / read_seconds, 2),
                round(4 / write_seconds, 2),
            )
        except OSError:
            return None, None
