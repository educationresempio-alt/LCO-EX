"""Safe, bounded decoding and repair of structured action-plan output."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class PlanErrorKind(str, Enum):
    JSON = "json"
    SCHEMA = "schema"
    ACTION = "action"
    PARAMETERS = "parameters"
    CITATIONS = "citations"


@dataclass(frozen=True)
class PlanValidationReport:
    valid: bool
    errors: tuple[str, ...] = ()
    kinds: tuple[PlanErrorKind, ...] = ()
    repaired: bool = False
    trace: tuple[str, ...] = ()

    @property
    def error_kinds(self) -> tuple[str, ...]:
        return tuple(kind.value for kind in self.kinds)

    def as_dict(self) -> dict[str, Any]:
        return {"valid": self.valid, "errors": list(self.errors), "kinds": list(self.error_kinds), "repaired": self.repaired, "trace": list(self.trace)}


@dataclass
class StructuredPlanDecoder:
    """Decode only the documented JSON contract; never executes model output."""
    alias_resolver: Any
    registry: Any
    plan_validator: Any
    repairable_kinds: frozenset[PlanErrorKind] = field(default_factory=lambda: frozenset({PlanErrorKind.JSON}))

    def validate(self, text: str, citations: set[str], max_steps: int) -> tuple[dict[str, Any] | None, PlanValidationReport]:
        trace = [f"input:length={len(text)}:sha256={hashlib.sha256(text.encode('utf-8', 'replace')).hexdigest()[:16]}"]
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, PlanValidationReport(False, (f"invalid JSON: {exc.msg}",), (PlanErrorKind.JSON,), trace=tuple(trace))
        if not isinstance(data, dict) or not isinstance(data.get("steps"), list):
            return None, PlanValidationReport(False, ("steps must be a list",), (PlanErrorKind.SCHEMA,), trace=tuple(trace))
        if len(data["steps"]) > max_steps:
            return None, PlanValidationReport(False, ("step limit exceeded",), (PlanErrorKind.SCHEMA,), trace=tuple(trace))
        for index, item in enumerate(data["steps"], 1):
            if not isinstance(item, dict):
                return None, PlanValidationReport(False, (f"step {index} must be an object",), (PlanErrorKind.SCHEMA,), trace=tuple(trace))
            if not isinstance(item.get("action"), str):
                return None, PlanValidationReport(False, (f"step {index} action is required",), (PlanErrorKind.SCHEMA,), trace=tuple(trace))
            try:
                canonical = self.alias_resolver.resolve(item["action"])
            except (ValueError, TypeError):
                return None, PlanValidationReport(False, (f"step {index} action is not allowlisted",), (PlanErrorKind.ACTION,), trace=tuple(trace))
            parameters = item.get("parameters")
            if not isinstance(parameters, dict):
                return None, PlanValidationReport(False, (f"step {index} parameters must be an object",), (PlanErrorKind.PARAMETERS,), trace=tuple(trace))
            if not isinstance(item.get("reason"), str) or not item["reason"].strip():
                return None, PlanValidationReport(False, (f"step {index} reason is required",), (PlanErrorKind.SCHEMA,), trace=tuple(trace))
            step_citations = item.get("citations")
            if not isinstance(step_citations, list) or not step_citations:
                return None, PlanValidationReport(False, (f"step {index} citations are required",), (PlanErrorKind.CITATIONS,), trace=tuple(trace))
            if not set(step_citations).issubset(citations):
                return None, PlanValidationReport(False, (f"step {index} citation is not in selected evidence",), (PlanErrorKind.CITATIONS,), trace=tuple(trace))
            item["action"] = canonical
        trace.append(f"validated:steps={len(data['steps'])}")
        return data, PlanValidationReport(True, trace=tuple(trace))


class SafePlanRepair:
    """At most one provider correction request, never an execution request."""
    def __init__(self, provider: Any, prompt_factory: Callable[[str, tuple[str, ...]], str] | None = None) -> None:
        self.provider = provider
        self.prompt_factory = prompt_factory or (lambda text, errors: "Return only corrected JSON. Fix only these errors: " + "; ".join(errors) + "\nOriginal JSON:\n" + text[:8000])

    def repair(self, original: str, report: PlanValidationReport) -> str:
        return self.provider.generate(self.prompt_factory(original, report.errors))
