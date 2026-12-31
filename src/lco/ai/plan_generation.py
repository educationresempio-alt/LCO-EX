"""Strict JSON-to-ActionPlan generation; model output is never executed directly."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, cast

from lco.knowledge import KnowledgeIndexLoader

from .actions import ActionRegistry
from .plan import ActionPlan, ActionStep, PlanState, PlanValidator
from .provider import OllamaProvider, ProviderUnavailableError
from .context import PlanContextBuilder, PlanGenerationTrace, QueryExpansionPolicy
from .catalog import ActionAliasResolver, ActionPromptBuilder
from .repair import PlanErrorKind, PlanValidationReport, SafePlanRepair, StructuredPlanDecoder


@dataclass(frozen=True)
class PlanGenerationRequest:
    objective: str
    max_steps: int = 5

    def validate(self) -> "PlanGenerationRequest":
        if not self.objective.strip() or self.max_steps < 1 or self.max_steps > 20:
            raise ValueError("invalid plan generation request")
        return self


@dataclass(frozen=True)
class PlanGenerationResult:
    plan: ActionPlan | None
    valid: bool
    fallback: bool
    reason: str
    raw_schema: dict[str, Any] | None = None
    trace: PlanGenerationTrace | None = None
    validation_report: PlanValidationReport | None = None
    repair_attempted: bool = False


class StructuredPlanGenerator:
    def __init__(self, provider: OllamaProvider | None, registry: ActionRegistry, loader: KnowledgeIndexLoader) -> None:
        self.provider = provider
        self.registry = registry
        self.loader = loader
        self.context_builder = PlanContextBuilder(loader)
        self.alias_resolver = ActionAliasResolver()
        self.prompt_builder = ActionPromptBuilder()
        self.decoder = StructuredPlanDecoder(self.alias_resolver, registry, PlanValidator(registry))
        self.metrics = {"valid": 0, "repaired": 0, "rejected": 0}

    def _prompt(self, request: PlanGenerationRequest) -> str:
        trace, _ = self.context_builder.build_with_expansion(request.objective, QueryExpansionPolicy())
        context = "\n".join(f"{item.evidence_id}: {item.title} source={item.source} excerpt={item.excerpt}" for item in trace.evidence)
        return self.prompt_builder.build(request.objective, context) + f"\nMaximum steps: {min(request.max_steps, 3)}. Return no other keys."

    def _generate_text(self, prompt: str) -> str:
        provider = cast(OllamaProvider, self.provider)
        structured = getattr(provider, "generate_structured", None)
        if callable(structured):
            return structured(prompt)
        return provider.generate(prompt)

    def generate(self, request: PlanGenerationRequest) -> PlanGenerationResult:
        request.validate()
        trace, missing = self.context_builder.build_with_expansion(request.objective, QueryExpansionPolicy())
        if not trace.sufficient:
            reason = "insufficient KB evidence" + (": " + ",".join(missing.missing_terms) if missing.missing_terms else "")
            self.metrics["rejected"] += 1
            return PlanGenerationResult(None, False, True, reason, trace=trace, validation_report=PlanValidationReport(False, (reason,), (PlanErrorKind.CITATIONS,)))
        if self.provider is None:
            self.metrics["rejected"] += 1
            return PlanGenerationResult(None, False, True, "provider unavailable", trace=trace, validation_report=PlanValidationReport(False, ("provider unavailable",), trace=("provider unavailable",)))
        try:
            text = self._generate_text(self._prompt(request))
        except (ProviderUnavailableError, ValueError) as exc:
            self.metrics["rejected"] += 1
            return PlanGenerationResult(None, False, True, str(exc), trace=trace, validation_report=PlanValidationReport(False, (str(exc),), trace=("provider unavailable",)))
        evidence_ids = set(trace.citations) | {e.evidence_id for e in trace.evidence}
        data, report = self.decoder.validate(text, evidence_ids, request.max_steps)
        repaired = False
        if data is None and report.kinds and report.kinds[0] in self.decoder.repairable_kinds:
            try:
                corrected = SafePlanRepair(self.provider).repair(text, report)
                repaired = True
                data, corrected_report = self.decoder.validate(corrected, evidence_ids, request.max_steps)
                report = PlanValidationReport(corrected_report.valid, corrected_report.errors, corrected_report.kinds, repaired=True, trace=report.trace + ("repair:attempt=1",) + corrected_report.trace)
            except (ProviderUnavailableError, ValueError):
                pass
        if data is None:
            self.metrics["rejected"] += 1
            return PlanGenerationResult(None, False, True, "; ".join(report.errors), trace=trace, validation_report=report, repair_attempted=repaired)
        try:
            steps = [ActionStep(str(index), item["action"], {str(k): str(v) for k, v in item.get("parameters", {}).items()}) for index, item in enumerate(data["steps"], 1)]
            plan = ActionPlan("generated", steps, bool(data.get("continue_on_error", False)))
            self.decoder.plan_validator.validate(plan)
            plan.state = PlanState.DRAFT
        except (ValueError, TypeError) as exc:
            self.metrics["rejected"] += 1
            failed = PlanValidationReport(False, (str(exc),), (PlanErrorKind.PARAMETERS,), repaired=repaired, trace=report.trace)
            return PlanGenerationResult(None, False, True, str(exc), trace=trace, validation_report=failed, repair_attempted=repaired)
        self.metrics["repaired" if repaired else "valid"] += 1
        return PlanGenerationResult(plan, True, False, "repaired and validated" if repaired else "validated", data, trace, PlanValidationReport(True, repaired=repaired, trace=report.trace), repaired)
