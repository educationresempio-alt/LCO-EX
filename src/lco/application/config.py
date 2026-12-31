"""Typed, local-only application configuration."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, fields
from pathlib import Path


class ConfigurationError(ValueError):
    """Raised when configuration is missing or invalid."""


@dataclass(frozen=True)
class ApplicationConfig:
    persistence_dir: Path = Path(".lco-state")
    application_id: str = "lco-local"
    logging_level: str = "INFO"
    enable_verification: bool = False
    enable_finalization: bool = False
    workspace: Path = Path(".")
    log_dir: Path = Path(".lco-logs")
    retry_limit: int = 0
    action_roots: tuple[Path, ...] = ()
    openclaw_web_domains: tuple[str, ...] = (
        "bing.com",
        "duckduckgo.com",
        "example.com",
        "regione.campania.it",
    )

    def validate(self) -> "ApplicationConfig":
        if not self.application_id.strip():
            raise ConfigurationError("application_id must not be empty")
        if self.retry_limit < 0:
            raise ConfigurationError("retry_limit must be non-negative")
        if self.logging_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigurationError("unsupported logging_level")
        if not all(domain and "/" not in domain for domain in self.openclaw_web_domains):
            raise ConfigurationError("openclaw_web_domains must contain bare domain names")
        return self

    @classmethod
    def runtime(cls) -> "ApplicationConfig":
        """Return the installed GUI configuration outside the application tree.

        Explicit JSON configuration wins.  Otherwise Windows keeps mutable state
        under ``%LOCALAPPDATA%\\LCO\\Data`` so an Alpha reinstall cannot replace it.
        """
        explicit = os.getenv("LCO_APP_CONFIG_PATH", "").strip()
        if explicit:
            return cls.from_json(explicit)
        configured_data = os.getenv("LCO_DATA_DIR", "").strip()
        local_app_data = os.getenv("LOCALAPPDATA", "").strip()
        if configured_data:
            data_root = Path(configured_data).expanduser().resolve()
        elif os.name == "nt" and local_app_data:
            data_root = (Path(local_app_data) / "LCO" / "Data").resolve()
        else:
            data_root = (Path.home() / ".local" / "share" / "lco").resolve()
        workspace = Path(
            os.getenv("LCO_WORKSPACE", str(data_root / "workspace"))
        ).expanduser().resolve()
        return cls(
            persistence_dir=data_root / "state",
            workspace=workspace,
            log_dir=data_root / "logs",
            action_roots=(workspace,),
        ).validate()

    @classmethod
    def from_json(cls, path: str | Path) -> "ApplicationConfig":
        source = Path(path)
        try:
            values = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ConfigurationError(f"unable to read configuration: {source}") from exc
        if not isinstance(values, dict):
            raise ConfigurationError("configuration must be a JSON object")
        allowed = {field.name for field in fields(cls)}
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise ConfigurationError(f"unknown configuration fields: {', '.join(unknown)}")
        for key in ("persistence_dir", "workspace", "log_dir"):
            if key in values:
                values[key] = Path(values[key])
        if "action_roots" in values:
            raw_roots = values["action_roots"]
            if not isinstance(raw_roots, list) or not all(
                isinstance(item, str) for item in raw_roots
            ):
                raise ConfigurationError("action_roots must be a JSON string list")
            values["action_roots"] = tuple(Path(item) for item in raw_roots)
        if "openclaw_web_domains" in values:
            raw_domains = values["openclaw_web_domains"]
            if not isinstance(raw_domains, list) or not all(
                isinstance(item, str) for item in raw_domains
            ):
                raise ConfigurationError("openclaw_web_domains must be a JSON string list")
            values["openclaw_web_domains"] = tuple(raw_domains)
        return cls(**values).validate()

    def to_json(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "persistence_dir": str(self.persistence_dir),
            "application_id": self.application_id,
            "logging_level": self.logging_level,
            "enable_verification": self.enable_verification,
            "enable_finalization": self.enable_finalization,
            "workspace": str(self.workspace),
            "log_dir": str(self.log_dir),
            "retry_limit": self.retry_limit,
            "action_roots": [str(item) for item in self.action_roots],
            "openclaw_web_domains": list(self.openclaw_web_domains),
        }
        target.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
