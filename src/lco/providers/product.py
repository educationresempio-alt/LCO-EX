"""Product-facing provider catalog and deterministic model routing.

The catalog is deliberately small: it describes providers without coupling the
agent engine to a concrete backend.  Health refresh is explicit, so opening the
GUI never causes an unexpected network call or model load.
"""
from __future__ import annotations

import logging
import builtins
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from lco.ai.provider import OllamaProvider, OllamaProviderConfig
from lco.coding.provider import QwenCodeProvider

LOGGER = logging.getLogger(__name__)


class ProviderKind(StrEnum):
    OLLAMA = "OLLAMA"
    QWEN_CODE = "QWEN_CODE"
    CLOUD = "CLOUD"


class ProviderState(StrEnum):
    UNKNOWN = "UNKNOWN"
    READY = "READY"
    WARNING = "WARNING"
    ERROR = "ERROR"


class RoutingMode(StrEnum):
    AUTO = "AUTO"
    MANUAL = "MANUAL"


class ProductTaskType(StrEnum):
    GENERAL = "GENERAL"
    CODING = "CODING"
    DOCUMENT = "DOCUMENT"
    BROWSER = "BROWSER"
    VERIFICATION = "VERIFICATION"


@dataclass(frozen=True)
class ProviderDescriptor:
    provider_id: str
    name: str
    kind: ProviderKind
    endpoint: str = ""
    default_model: str = ""
    models: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    available: bool = False
    state: ProviderState = ProviderState.UNKNOWN
    latency_ms: float | None = None
    last_error: str = ""
    context_window: int | None = None
    tool_support: bool = False

    def as_dict(self, *, technical: bool = True) -> dict[str, object]:
        payload = asdict(self)
        payload["kind"] = self.kind.value
        payload["state"] = self.state.value
        if not technical:
            payload["endpoint"] = ""
            payload["models"] = []
        return payload


@dataclass(frozen=True)
class RoutingDecision:
    mode: RoutingMode
    task_type: ProductTaskType
    provider_id: str
    model: str
    reason: str
    fallbacks: tuple[tuple[str, str], ...] = ()
    tool_support: bool = False
    candidates: tuple[tuple[str, str], ...] = ()

    def as_dict(self, *, technical: bool = True) -> dict[str, object]:
        return {
            "mode": self.mode.value,
            "task_type": self.task_type.value,
            "provider": self.provider_id if technical else "LCO AI",
            "model": self.model if technical else "LCO AI",
            "reason": self.reason,
            "fallbacks": [list(item) for item in self.fallbacks] if technical else [],
            "tool_support": self.tool_support,
            "candidates": [list(item) for item in self.candidates] if technical else [],
        }


class ProviderCatalog:
    """Mutable, in-memory catalog with explicit health refresh."""

    def __init__(self, descriptors: Iterable[ProviderDescriptor] = ()) -> None:
        self._descriptors: dict[str, ProviderDescriptor] = {
            item.provider_id: item for item in descriptors
        }

    @classmethod
    def from_settings(
        cls,
        ollama: OllamaProviderConfig,
        *,
        qwen_executable: str | Path | None = None,
        qwen_model: str = "",
        extra_ollama_endpoints: Iterable[str] = (),
    ) -> "ProviderCatalog":
        endpoints: list[str] = [ollama.endpoint]
        endpoints.extend(item for item in extra_ollama_endpoints if item and item not in endpoints)
        descriptors: list[ProviderDescriptor] = []
        for endpoint in endpoints:
            host = (urlparse(endpoint).hostname or "").casefold()
            local = host in {"localhost", "127.0.0.1", "::1"}
            identifier = "ollama-local" if local else "ollama-lan"
            if any(item.provider_id == identifier for item in descriptors):
                identifier = f"{identifier}-{len(descriptors)}"
            descriptors.append(
                ProviderDescriptor(
                    identifier,
                    "Ollama locale" if local else "Ollama LAN",
                    ProviderKind.OLLAMA,
                    endpoint,
                    ollama.model,
                    (ollama.model,),
                    ("text", "structured_json"),
                    context_window=ollama.max_prompt_characters,
                )
            )
        configured_qwen_model = qwen_model.strip()
        descriptors.append(
            ProviderDescriptor(
                "qwen-code",
                "Qwen Code coding runtime",
                ProviderKind.QWEN_CODE,
                ollama.endpoint,
                configured_qwen_model,
                (configured_qwen_model,) if configured_qwen_model else (),
                ("coding", "filesystem", "structured_edit", "tools"),
                tool_support=True,
            )
        )
        return cls(descriptors)

    def list(self) -> tuple[ProviderDescriptor, ...]:
        return tuple(self._descriptors[key] for key in sorted(self._descriptors))

    def get(self, provider_id: str) -> ProviderDescriptor:
        try:
            return self._descriptors[provider_id]
        except KeyError as exc:
            raise KeyError(f"unknown provider: {provider_id}") from exc

    def register(self, descriptor: ProviderDescriptor) -> None:
        if not descriptor.provider_id.strip():
            raise ValueError("provider_id is required")
        self._descriptors[descriptor.provider_id] = descriptor

    def refresh(
        self,
        *,
        run_inference: bool = False,
        qwen_executable: str | Path | None = None,
    ) -> tuple[ProviderDescriptor, ...]:
        for descriptor in self.list():
            if descriptor.kind is ProviderKind.OLLAMA:
                self._refresh_ollama(descriptor, run_inference=run_inference)
            elif descriptor.kind is ProviderKind.QWEN_CODE:
                self._refresh_qwen(descriptor, qwen_executable=qwen_executable)
        return self.list()

    def _refresh_ollama(self, descriptor: ProviderDescriptor, *, run_inference: bool) -> None:
        try:
            base = OllamaProviderConfig.from_env()
            config = OllamaProviderConfig(
                descriptor.endpoint,
                descriptor.default_model,
                base.timeout_seconds,
                base.retries,
                base.temperature,
                base.max_tokens,
                base.max_prompt_characters,
            )
            health = OllamaProvider(config).probe_health(run_inference=run_inference)
            models = tuple(OllamaProvider(config).models()) if health.available else descriptor.models
            state = ProviderState.READY if health.available and health.model_available else ProviderState.WARNING
            self.register(replace(descriptor, models=models or descriptor.models, available=health.available and health.model_available, state=state, latency_ms=health.latency_ms, last_error=health.last_error, context_window=config.max_prompt_characters))
        except Exception as exc:  # health reporting must never break the GUI
            self.register(replace(descriptor, available=False, state=ProviderState.ERROR, last_error=f"{type(exc).__name__}: {exc}"))

    def _refresh_qwen(self, descriptor: ProviderDescriptor, *, qwen_executable: str | Path | None) -> None:
        try:
            status = QwenCodeProvider(qwen_executable, endpoint=descriptor.endpoint, model=descriptor.default_model).availability()
            available = bool(status.get("available") and status.get("model_configured"))
            model = str(status.get("model", descriptor.default_model))
            self.register(replace(descriptor, default_model=model, models=(model,) if model else descriptor.models, available=available, state=ProviderState.READY if available else ProviderState.WARNING, last_error=str(status.get("stderr", "")), latency_ms=None))
        except Exception as exc:
            self.register(replace(descriptor, available=False, state=ProviderState.ERROR, last_error=f"{type(exc).__name__}: {exc}"))

    def as_dict(self, *, technical: bool = True) -> builtins.list[dict[str, object]]:
        return [item.as_dict(technical=technical) for item in self.list()]


class ModelRouter:
    """Small policy router for AUTO and MANUAL selection."""

    def __init__(self, catalog: ProviderCatalog, *, mode: RoutingMode = RoutingMode.AUTO, fallback_models: Iterable[str] = ()) -> None:
        self.catalog = catalog
        self.mode = RoutingMode(mode)
        self.fallback_models = tuple(str(item) for item in fallback_models if str(item).strip())

    def route(
        self,
        task_type: ProductTaskType | str,
        *,
        complexity: int = 1,
        tools: bool = False,
        mode: RoutingMode | str | None = None,
        provider_id: str | None = None,
        model: str | None = None,
    ) -> RoutingDecision:
        task = ProductTaskType(task_type)
        selected_mode = RoutingMode(mode or self.mode)
        if not 1 <= complexity <= 5:
            raise ValueError("complexity must be between 1 and 5")
        descriptors = [item for item in self.catalog.list() if item.available and item.state is ProviderState.READY]
        if selected_mode is RoutingMode.MANUAL:
            if not provider_id:
                raise ValueError("manual routing requires provider_id")
            chosen = self.catalog.get(provider_id)
            if not chosen.available or chosen.state is not ProviderState.READY:
                raise RuntimeError(f"provider unavailable: {provider_id}")
            selected_model = model or chosen.default_model
            if selected_model not in chosen.models and selected_model != chosen.default_model:
                raise RuntimeError(f"model unavailable: {selected_model}")
            reason = f"Manual selection: provider={provider_id}, model={selected_model}"
            return RoutingDecision(selected_mode, task, provider_id, selected_model, reason, tool_support=chosen.tool_support, candidates=((provider_id, selected_model),))
        if not descriptors:
            raise RuntimeError("no ready model provider")
        def rank(item: ProviderDescriptor) -> tuple[int, int, str]:
            coding = item.kind is ProviderKind.QWEN_CODE
            if tools or task is ProductTaskType.CODING:
                preference = 0 if coding else 1
            else:
                preference = 0 if item.kind is ProviderKind.OLLAMA else 1
            if complexity >= 4 and item.kind is ProviderKind.OLLAMA and "qwen3.6" in item.default_model:
                preference -= 1
            return preference, 0 if item.default_model else 1, item.provider_id
        ordered = sorted(descriptors, key=rank)
        chosen = ordered[0]
        selected_model = chosen.default_model
        reason = f"Selected {selected_model} because task_type={task.value.lower()} and tools={str(tools).lower()}"
        LOGGER.info(reason)
        candidates = tuple((item.provider_id, item.default_model) for item in ordered)
        fallback_candidates: list[tuple[str, str]] = []
        for fallback_model in self.fallback_models:
            for descriptor in ordered:
                if fallback_model in descriptor.models and (descriptor.provider_id, fallback_model) != (chosen.provider_id, selected_model):
                    candidate = (descriptor.provider_id, fallback_model)
                    if candidate not in fallback_candidates:
                        fallback_candidates.append(candidate)
        for candidate in candidates[1:]:
            if candidate not in fallback_candidates:
                fallback_candidates.append(candidate)
        fallbacks = tuple(fallback_candidates)
        return RoutingDecision(selected_mode, task, chosen.provider_id, selected_model, reason, fallbacks, chosen.tool_support, candidates)
