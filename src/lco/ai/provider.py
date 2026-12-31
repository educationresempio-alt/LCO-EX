"""Small, bounded Ollama HTTP client; no arbitrary code execution."""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Mapping
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4


class ProviderUnavailableError(RuntimeError):
    """Raised when Ollama cannot be reached or returns an invalid response."""


class ProviderHealthState(StrEnum):
    UNKNOWN = "UNKNOWN"
    READY = "READY"
    WORKING = "WORKING"
    LOADING = "LOADING"
    DEGRADED_CPU = "DEGRADED_CPU"
    OFFLINE = "OFFLINE"


@dataclass(frozen=True)
class OllamaGenerationTelemetry:
    request_id: str
    endpoint: str
    model: str
    timestamp: str
    latency_ms: float
    prompt_eval_count: int
    eval_count: int
    tokens_per_second: float | None
    retry_count: int
    structured: bool
    response_empty: bool
    success: bool
    error: str = ""

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ProviderHealth:
    state: ProviderHealthState
    available: bool
    model_available: bool
    model_loaded: bool
    backend: str
    size_vram_bytes: int
    latency_ms: float | None
    tokens_per_second: float | None
    version: str
    last_error: str = ""

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["state"] = self.state.value
        return payload


DEFAULT_OLLAMA_ENDPOINT = "http://localhost:11434"
PREFERRED_LOCAL_MODELS = ("gemma3:12b", "qwen3-coder:30b", "qwen3:14b", "qwen3:8b")


@dataclass(frozen=True)
class OllamaProviderConfig:
    endpoint: str
    model: str
    timeout_seconds: float = 30.0
    retries: int = 1
    temperature: float = 0.1
    max_tokens: int = 512
    max_prompt_characters: int = 64_000

    def validate(self) -> "OllamaProviderConfig":
        if not self.endpoint.startswith(("http://", "https://")):
            raise ValueError("endpoint must be an HTTP URL")
        if (
            not self.model.strip()
            or self.timeout_seconds <= 0
            or self.retries < 0
            or not 0 <= self.temperature <= 2
            or self.max_tokens < 32
            or self.max_prompt_characters < 1_000
        ):
            raise ValueError("invalid Ollama configuration")
        return self

    @classmethod
    def from_env(cls) -> "OllamaProviderConfig":
        endpoint = os.getenv("LCO_OLLAMA_ENDPOINT", "")
        model = os.getenv("LCO_OLLAMA_MODEL", "")
        settings: dict[str, object] = {}
        config_path = os.getenv("LCO_CONFIG_PATH") or os.path.join(os.path.expanduser("~"), ".lco", "config.json")
        try:
            with open(config_path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("ollama"), dict):
                settings = raw["ollama"]
        except (OSError, json.JSONDecodeError):
            settings = {}
        endpoint = endpoint or str(settings.get("endpoint", "")) or DEFAULT_OLLAMA_ENDPOINT
        # An explicit user setting always wins. Gemma is only the safe default
        # for an otherwise unconfigured local Ollama installation.
        model = model or str(settings.get("model", "")) or PREFERRED_LOCAL_MODELS[0]
        timeout = os.getenv("LCO_OLLAMA_TIMEOUT", str(settings.get("timeout_seconds", "30")))
        retries = os.getenv("LCO_OLLAMA_RETRIES", str(settings.get("retries", "1")))
        return cls(endpoint, model, float(timeout), int(retries)).validate()


class OllamaProvider:
    def __init__(self, config: OllamaProviderConfig) -> None:
        self.config = config.validate()
        self._telemetry_lock = threading.Lock()
        self._last_telemetry: OllamaGenerationTelemetry | None = None

    @property
    def last_telemetry(self) -> OllamaGenerationTelemetry | None:
        with self._telemetry_lock:
            return self._last_telemetry

    def _record_telemetry(self, telemetry: OllamaGenerationTelemetry) -> None:
        with self._telemetry_lock:
            self._last_telemetry = telemetry

    def _get(self, path: str) -> dict:
        request = Request(self.config.endpoint.rstrip("/") + path, method="GET")
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, URLError, json.JSONDecodeError) as exc:
            raise ProviderUnavailableError(str(exc)) from exc
        if not isinstance(payload, dict):
            raise ProviderUnavailableError("invalid Ollama response")
        return payload

    def models(self) -> list[str]:
        return [str(item["name"]) for item in self._get("/api/tags").get("models", []) if isinstance(item, dict) and item.get("name")]

    def health(self) -> dict[str, object]:
        return self.probe_health(run_inference=False).as_dict()

    def probe_health(self, *, run_inference: bool = True) -> ProviderHealth:
        """Probe endpoint, model load state and an optional bounded real inference."""
        started = time.perf_counter()
        try:
            version = str(self._get("/api/version").get("version", ""))
            models = self.models()
            running = self._get("/api/ps").get("models", [])
            loaded_item = next(
                (
                    item
                    for item in running
                    if isinstance(item, dict) and item.get("name") == self.config.model
                ),
                None,
            )
            size_vram = (
                int(loaded_item.get("size_vram", 0))
                if isinstance(loaded_item, dict)
                else 0
            )
            model_available = self.config.model in models
            if not model_available:
                return ProviderHealth(
                    ProviderHealthState.OFFLINE,
                    True,
                    False,
                    False,
                    "UNKNOWN",
                    size_vram,
                    round((time.perf_counter() - started) * 1000, 2),
                    None,
                    version,
                    "configured model is not installed",
                )
            tokens_per_second: float | None = None
            if run_inference:
                body = json.dumps(
                    {
                        "model": self.config.model,
                        "prompt": "Rispondi soltanto: OK",
                        "stream": False,
                        "keep_alive": "5m",
                        **({"think": False} if self.config.model == "qwen3:8b" else {}),
                        "options": {"temperature": 0, "num_predict": 4},
                    }
                ).encode("utf-8")
                request = Request(
                    self.config.endpoint.rstrip("/") + "/api/generate",
                    data=body,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(request, timeout=self.config.timeout_seconds) as response:
                    result = json.loads(response.read().decode("utf-8"))
                if not isinstance(result, dict) or not str(result.get("response", "")).strip():
                    raise ProviderUnavailableError("minimal inference returned no text")
                count = int(result.get("eval_count", 0))
                duration_ns = int(result.get("eval_duration", 0))
                if count > 0 and duration_ns > 0:
                    tokens_per_second = round(count / (duration_ns / 1_000_000_000), 2)
                running = self._get("/api/ps").get("models", [])
                loaded_item = next(
                    (
                        item
                        for item in running
                        if isinstance(item, dict)
                        and item.get("name") == self.config.model
                    ),
                    None,
                )
                size_vram = (
                    int(loaded_item.get("size_vram", 0))
                    if isinstance(loaded_item, dict)
                    else 0
                )
            loaded = isinstance(loaded_item, dict)
            backend = "GPU" if size_vram > 0 else ("CPU" if loaded else "UNKNOWN")
            state = (
                ProviderHealthState.READY
                if backend == "GPU" or not loaded
                else ProviderHealthState.DEGRADED_CPU
            )
            return ProviderHealth(
                state,
                True,
                True,
                loaded,
                backend,
                size_vram,
                round((time.perf_counter() - started) * 1000, 2),
                tokens_per_second,
                version,
            )
        except (
            OSError,
            URLError,
            ValueError,
            json.JSONDecodeError,
            ProviderUnavailableError,
        ) as exc:
            return ProviderHealth(
                ProviderHealthState.OFFLINE,
                False,
                False,
                False,
                "UNKNOWN",
                0,
                round((time.perf_counter() - started) * 1000, 2),
                None,
                "",
                f"{type(exc).__name__}: {exc}",
            )

    def generate(
        self,
        prompt: str,
        runtime_options: Mapping[str, int | float] | None = None,
        *,
        request_id: str = "",
    ) -> str:
        return self._generate(
            prompt,
            structured=False,
            runtime_options=runtime_options,
            request_id=request_id,
        )

    def generate_structured(
        self,
        prompt: str,
        runtime_options: Mapping[str, int | float] | None = None,
        *,
        request_id: str = "",
    ) -> str:
        """Request JSON mode when supported by Ollama, with bounded decoding."""
        return self._generate(
            prompt,
            structured=True,
            runtime_options=runtime_options,
            request_id=request_id,
        )

    def _generate(
        self,
        prompt: str,
        structured: bool,
        runtime_options: Mapping[str, int | float] | None = None,
        request_id: str = "",
    ) -> str:
        if len(prompt) > self.config.max_prompt_characters:
            raise ValueError("prompt context exceeds local safety limit")
        safe_option_names = {
            "num_ctx",
            "num_predict",
            "num_thread",
            "num_batch",
            "num_gpu",
            "temperature",
            "top_p",
            "top_k",
            "repeat_penalty",
            "seed",
        }
        options: dict[str, int | float] = {
            "temperature": self.config.temperature,
            "num_predict": self.config.max_tokens,
        }
        if runtime_options:
            options.update(
                {
                    key: value
                    for key, value in runtime_options.items()
                    if key in safe_option_names and isinstance(value, (int, float))
                }
            )
        payload: dict[str, object] = {
            "model": self.config.model,
            "prompt": prompt,
            "stream": False,
            "options": options,
        }
        if structured:
            payload["format"] = "json"
            if self.config.model == "qwen3:8b":
                payload["think"] = False
        body = json.dumps(payload).encode("utf-8")
        last: Exception | None = None
        started = time.perf_counter()
        telemetry_id = request_id.strip() or uuid4().hex
        timestamp = datetime.now(UTC).isoformat()
        for attempt in range(self.config.retries + 1):
            request = Request(self.config.endpoint.rstrip("/") + "/api/generate", data=body, headers={"Content-Type": "application/json"}, method="POST")
            try:
                with urlopen(request, timeout=self.config.timeout_seconds) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                answer = payload.get("response") if isinstance(payload, dict) else None
                if isinstance(answer, str) and answer.strip():
                    prompt_raw = payload.get("prompt_eval_count", 0)
                    eval_raw = payload.get("eval_count", 0)
                    duration_raw = payload.get("eval_duration", 0)
                    prompt_count = int(prompt_raw) if isinstance(prompt_raw, (int, float, str)) else 0
                    eval_count = int(eval_raw) if isinstance(eval_raw, (int, float, str)) else 0
                    eval_duration = int(duration_raw) if isinstance(duration_raw, (int, float, str)) else 0
                    tokens_per_second = (
                        round(eval_count / (eval_duration / 1_000_000_000), 2)
                        if eval_count > 0 and eval_duration > 0
                        else None
                    )
                    self._record_telemetry(
                        OllamaGenerationTelemetry(
                            telemetry_id,
                            self.config.endpoint,
                            self.config.model,
                            timestamp,
                            round((time.perf_counter() - started) * 1000, 2),
                            prompt_count,
                            eval_count,
                            tokens_per_second,
                            attempt,
                            structured,
                            False,
                            True,
                        )
                    )
                    return answer.strip()
                raise ProviderUnavailableError("Ollama response has no text")
            except (OSError, URLError, json.JSONDecodeError, ProviderUnavailableError) as exc:
                last = exc
                if attempt < self.config.retries:
                    time.sleep(0.05)
        self._record_telemetry(
            OllamaGenerationTelemetry(
                telemetry_id,
                self.config.endpoint,
                self.config.model,
                timestamp,
                round((time.perf_counter() - started) * 1000, 2),
                0,
                0,
                None,
                self.config.retries,
                structured,
                True,
                False,
                f"{type(last).__name__}: {last}" if last is not None else "provider unavailable",
            )
        )
        raise ProviderUnavailableError(str(last))
