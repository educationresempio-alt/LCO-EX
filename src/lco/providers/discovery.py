"""Discover installed tools and local hardware without reading credentials."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from urllib.request import Request, urlopen
import json


@dataclass(frozen=True)
class ToolCapability:
    name: str
    installed: bool
    version: str = ""
    modes: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProviderCapability:
    name: str
    endpoint: str
    available: bool
    authenticated: bool | None
    latency_ms: float | None = None
    models: tuple[str, ...] = ()


@dataclass(frozen=True)
class LocalHardwareProfile:
    platform: str
    cpu_count: int
    memory_bytes: int | None
    gpu: str = "unknown"
    vram_bytes: int | None = None


@dataclass(frozen=True)
class CapabilityReport:
    tools: tuple[ToolCapability, ...]
    providers: tuple[ProviderCapability, ...]
    hardware: LocalHardwareProfile
    qwen_models: tuple[str, ...]
    missing: tuple[str, ...] = ()

    @property
    def local_models(self) -> tuple[str, ...]:
        """All locally reported models, including non-Qwen families."""
        return tuple(
            model
            for provider in self.providers
            for model in provider.models
        )

    def as_dict(self) -> dict[str, object]:
        return {"tools": [asdict(item) for item in self.tools], "providers": [asdict(item) for item in self.providers], "hardware": asdict(self.hardware), "qwen_models": self.qwen_models, "local_models": self.local_models, "missing": self.missing}


class CapabilityDiscovery:
    def __init__(self, ollama_endpoint: str | None = None) -> None:
        self.ollama_endpoint = ollama_endpoint or os.getenv(
            "LCO_OLLAMA_ENDPOINT", "http://localhost:11434"
        )

    def discover(self) -> CapabilityReport:
        tools = tuple(self._tool(name, ("--version",)) for name in ("codex", "claude"))
        providers = (self._ollama(),)
        hardware = self._hardware()
        models = tuple(model for provider in providers for model in provider.models if "qwen" in model.casefold())
        missing = tuple(tool.name for tool in tools if not tool.installed)
        return CapabilityReport(tools, providers, hardware, models, missing)

    def _tool(self, name: str, args: tuple[str, ...]) -> ToolCapability:
        executable = shutil.which(name)
        if not executable:
            return ToolCapability(name, False)
        try:
            completed = subprocess.run((executable, *args), capture_output=True, text=True, timeout=3, check=False)
            version = (completed.stdout or completed.stderr).strip().splitlines()[0][:120]
        except (OSError, subprocess.SubprocessError):
            version = "unavailable"
        return ToolCapability(name, True, version, ("cli", "dry-run"))

    def _ollama(self) -> ProviderCapability:
        endpoint = self.ollama_endpoint or ""
        started = time.perf_counter()
        try:
            request = Request(endpoint.rstrip("/") + "/api/tags", method="GET")
            with urlopen(request, timeout=3) as response:
                payload = json.loads(response.read().decode("utf-8"))
            models = tuple(str(item["name"]) for item in payload.get("models", []) if isinstance(item, dict) and item.get("name"))
            return ProviderCapability("ollama", endpoint, True, None, round((time.perf_counter() - started) * 1000, 2), models)
        except (OSError, ValueError, json.JSONDecodeError):
            return ProviderCapability("ollama", endpoint, False, None, None, ())

    @staticmethod
    def _hardware() -> LocalHardwareProfile:
        memory = None
        if hasattr(os, "sysconf"):
            try:
                memory = int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE"))
            except (OSError, ValueError):
                memory = None
        elif hasattr(__import__("ctypes"), "windll"):
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("memory_load", ctypes.c_ulong),
                            ("total", ctypes.c_ulonglong), ("available", ctypes.c_ulonglong),
                            ("pagefile_total", ctypes.c_ulonglong), ("pagefile_available", ctypes.c_ulonglong),
                            ("virtual_total", ctypes.c_ulonglong), ("virtual_available", ctypes.c_ulonglong),
                            ("extended_virtual_available", ctypes.c_ulonglong)]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                memory = int(status.total)
        return LocalHardwareProfile(platform.platform(), os.cpu_count() or 1, memory)
