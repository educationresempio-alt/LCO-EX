"""Capability-based local model selection and safe substitution."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    HardwareProfile,
    LocalModelProfile,
    LocalTaskKind,
    ModelRoutingDecision,
    ModelScore,
    OperationalProfile,
    TaskResourceDemand,
)
from .resource_manager import LocalIntelligenceResourceManager


class LocalModelRouter:
    def __init__(
        self,
        resource_manager: LocalIntelligenceResourceManager,
        benchmark_path: Path = Path(
            ".lco-state/local-intelligence/model-benchmarks.json"
        ),
        preferred_model: str = "gemma3:12b",
    ) -> None:
        self.resource_manager = resource_manager
        self.benchmark_path = benchmark_path
        self.preferred_model = preferred_model

    def route(
        self,
        demand: TaskResourceDemand,
        profile: OperationalProfile,
        hardware: HardwareProfile | None = None,
    ) -> ModelRoutingDecision:
        demand.validate()
        observed = hardware or self.resource_manager.load() or self.resource_manager.refresh(task_demand=demand)
        if not observed.models:
            raise RuntimeError("no authorized local model is available")
        benchmark = self._benchmarks()
        scored_with_size = [
            (
                self._score(model, demand, observed, benchmark),
                model.size_bytes if model.size_bytes is not None else 2**63,
            )
            for model in observed.models
        ]
        scored_with_size.sort(
            key=lambda item: (
                -item[0].score,
                item[1],
                item[0].model.casefold(),
            )
        )
        scored = tuple(item[0] for item in scored_with_size)
        compatible = [item for item in scored if item.compatible]
        if not compatible:
            raise RuntimeError("no installed local model satisfies task capabilities")
        selected = compatible[0]
        options = self.resource_manager.runtime_options(
            observed, demand, profile, reproducible=False
        )
        fallback = tuple(item.model for item in compatible[1:4])
        return ModelRoutingDecision(
            selected_model=selected.model,
            task_kind=demand.task_kind,
            profile=profile,
            options=options,
            candidates=scored,
            reason="minimum sufficient local model selected from observed capabilities and verified benchmark history",
            fallback_models=fallback,
        )

    def substitute(
        self, decision: ModelRoutingDecision, failed_model: str
    ) -> str | None:
        return next(
            (item for item in decision.fallback_models if item != failed_model),
            None,
        )

    def _score(
        self,
        model: LocalModelProfile,
        demand: TaskResourceDemand,
        hardware: HardwareProfile,
        benchmark: dict[str, dict[str, float]],
    ) -> ModelScore:
        lowered = model.name.casefold()
        reasons: list[str] = []
        compatible = not demand.vision_required or "vision" in model.capabilities
        score = 0.45
        if model.name == self.preferred_model:
            score += 0.18
            reasons.append("preferred verified local model")
        if demand.task_kind is LocalTaskKind.CODING and "coding" in model.capabilities:
            score += 0.22
            reasons.append("coding capability")
        elif demand.task_kind is LocalTaskKind.CODING:
            score -= 0.15
            reasons.append("no explicit coding specialization")
        if demand.task_kind is LocalTaskKind.VISION and "vision" in model.capabilities:
            score += 0.25
            reasons.append("vision capability")
        if demand.structured_output and "json" in model.capabilities:
            score += 0.08
            reasons.append("structured JSON capability")
        if model.loaded:
            score += 0.03
            reasons.append("already loaded")
        size_gib = (model.size_bytes or 0) / 1024**3
        vram = max((item.vram_total_bytes or 0 for item in hardware.gpus), default=0) / 1024**3
        if vram and size_gib > vram * 1.25:
            score -= 0.12
            reasons.append("requires partial CPU/RAM offload")
        elif vram and size_gib <= vram:
            score += 0.06
            reasons.append("fits observed VRAM")
        if "gemma3" in lowered and demand.task_kind in {
            LocalTaskKind.GENERAL,
            LocalTaskKind.DOCUMENT,
            LocalTaskKind.TOOL_PLANNING,
            LocalTaskKind.VERIFICATION,
        }:
            score += 0.08
            reasons.append("balanced reasoning model")
        recorded = benchmark.get(model.name, {})
        category = demand.task_kind.value.casefold()
        if category in recorded:
            score += min(0.2, max(-0.2, float(recorded[category]) * 0.2))
            reasons.append("local benchmark evidence")
        latency_ms = recorded.get("__latency_ms__")
        if latency_ms is not None:
            if latency_ms <= 3_000:
                score += 0.04
                reasons.append("low measured local latency")
            elif latency_ms > 30_000:
                score -= 0.08
                reasons.append("high measured local latency")
        if not compatible:
            score = -1.0
            reasons.append("required capability missing")
        return ModelScore(model.name, round(score, 4), tuple(reasons), compatible)

    def _benchmarks(self) -> dict[str, dict[str, float]]:
        try:
            raw: Any = json.loads(self.benchmark_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        results: dict[str, dict[str, float]] = {}
        for model, values in raw.get("scores", {}).items():
            if isinstance(values, dict):
                results[str(model)] = {
                    str(key): float(value)
                    for key, value in values.items()
                    if isinstance(value, (int, float))
                }
        for model, value in raw.get("latency_ms", {}).items():
            if isinstance(value, (int, float)):
                results.setdefault(str(model), {})["__latency_ms__"] = float(value)
        return results
