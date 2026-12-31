"""Single productization settings view over the existing LCO configuration."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from lco.ai.provider import OllamaProviderConfig

from .config import ApplicationConfig


@dataclass(frozen=True)
class ProductSettings:
    ollama_endpoint: str
    primary_model: str
    fallback_model: str
    fallback_models: tuple[str, ...] = ()
    routing_mode: str = "AUTO"
    workspace: Path = Path(".")
    timeout_seconds: float = 30.0
    retry_limit: int = 2
    browser_cdp_enabled: bool = True
    logging_level: str = "INFO"

    def validate(self) -> "ProductSettings":
        if not self.ollama_endpoint.startswith(("http://", "https://")):
            raise ValueError("ollama_endpoint must be an HTTP URL")
        if not self.primary_model.strip() or not self.fallback_model.strip() or not all(item.strip() for item in self.fallback_models):
            raise ValueError("primary_model and fallback_model are required")
        if self.routing_mode not in {"AUTO", "MANUAL"}:
            raise ValueError("routing_mode must be AUTO or MANUAL")
        if self.timeout_seconds <= 0 or self.retry_limit < 0:
            raise ValueError("invalid timeout/retry configuration")
        return self

    @classmethod
    def from_application(cls, config: ApplicationConfig, path: str | Path | None = None) -> "ProductSettings":
        provider = OllamaProviderConfig.from_env()
        configured_path = path or os.getenv("LCO_CONFIG_PATH")
        source = Path(configured_path) if configured_path else Path.home() / ".lco" / "config.json"
        raw: dict[str, object] = {}
        try:
            loaded = json.loads(source.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError):
            pass
        product = raw.get("productization", {})
        product_values = product if isinstance(product, dict) else {}
        fallback = str(product_values.get("fallback_model", "qwen3.6:35b-a3b"))
        raw_fallbacks = product_values.get("fallback_models", [fallback])
        fallback_models = tuple(str(item) for item in raw_fallbacks if isinstance(item, (str, int))) if isinstance(raw_fallbacks, list) else (fallback,)
        if not fallback_models:
            fallback_models = (fallback,)
        return cls(
            provider.endpoint,
            provider.model,
            fallback,
            fallback_models,
            str(product_values.get("routing_mode", "AUTO")).upper(),
            config.workspace,
            float(product_values.get("timeout_seconds", provider.timeout_seconds)),
            int(product_values.get("retry_limit", max(config.retry_limit, 2))),
            bool(product_values.get("browser_cdp_enabled", True)),
            config.logging_level,
        ).validate()

    def as_dict(self) -> dict[str, object]:
        payload = asdict(self)
        payload["workspace"] = str(self.workspace)
        return payload

    def to_json(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        existing: dict[str, object] = {}
        try:
            loaded = json.loads(target.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            pass
        existing["productization"] = {
            "fallback_model": self.fallback_model,
            "fallback_models": list(self.fallback_models or (self.fallback_model,)),
            "routing_mode": self.routing_mode,
            "timeout_seconds": self.timeout_seconds,
            "retry_limit": self.retry_limit,
            "browser_cdp_enabled": self.browser_cdp_enabled,
        }
        target.write_text(json.dumps(existing, indent=2, sort_keys=True), encoding="utf-8")
