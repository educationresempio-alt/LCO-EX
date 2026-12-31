"""Deterministic minimum-sufficient routing without provider invocation."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .contracts import CapabilityRegistry, CapabilityTier, ProviderCapabilityRecord


class TaskClassification(str, Enum):
    SIMPLE = "SIMPLE"
    ANALYSIS = "ANALYSIS"
    COMPLEX = "COMPLEX"


@dataclass(frozen=True)
class QualityRequirement:
    minimum_score: float = 0.7
    privacy_required: bool = True


@dataclass(frozen=True)
class EscalationJustification:
    required: bool
    reason: str
    local_candidates: tuple[str, ...] = ()
    approved: bool = False


@dataclass(frozen=True)
class RoutingDecision:
    provider_id: str | None
    tier: CapabilityTier | None
    classification: TaskClassification
    justification: EscalationJustification


class TaskClassifier:
    def classify(self, objective: str) -> TaskClassification:
        text = objective.casefold()
        if any(word in text for word in ("refactor", "architecture", "complex", "multi-file")):
            return TaskClassification.COMPLEX
        if any(word in text for word in ("analy", "review", "debug", "design")):
            return TaskClassification.ANALYSIS
        return TaskClassification.SIMPLE


class MinimumSufficientPolicy:
    _order = (CapabilityTier.LOCAL_SMALL, CapabilityTier.LOCAL_MEDIUM,
              CapabilityTier.LOCAL_LARGE, CapabilityTier.CLIENT_STANDARD,
              CapabilityTier.CLIENT_PREMIUM)

    def choose(self, records: tuple[ProviderCapabilityRecord, ...], classification: TaskClassification,
               requirement: QualityRequirement) -> ProviderCapabilityRecord | None:
        needed = {TaskClassification.SIMPLE: 0, TaskClassification.ANALYSIS: 1, TaskClassification.COMPLEX: 2}[classification]
        eligible = [record for record in records if record.available and (not requirement.privacy_required or record.tier.value.startswith("LOCAL"))]
        eligible.sort(key=lambda record: (self._order.index(record.tier), record.estimated_cost, record.provider_id))
        for record in eligible:
            if len(record.capabilities) >= needed:
                return record
        return None


class LocalCloudRouter:
    def __init__(self, registry: CapabilityRegistry, policy: MinimumSufficientPolicy | None = None) -> None:
        self.registry = registry
        self.policy = policy or MinimumSufficientPolicy()

    def decide(self, objective: str, requirement: QualityRequirement = QualityRequirement()) -> RoutingDecision:
        classification = TaskClassifier().classify(objective)
        local = self.policy.choose(self.registry.records(), classification, requirement)
        if local is not None:
            return RoutingDecision(local.provider_id, local.tier, classification, EscalationJustification(False, "local capability is sufficient", (local.provider_id,), True))
        candidates = tuple(record.provider_id for record in self.registry.records() if record.available)
        return RoutingDecision(None, None, classification, EscalationJustification(True, "no eligible local capability satisfies requirements", candidates, False))
