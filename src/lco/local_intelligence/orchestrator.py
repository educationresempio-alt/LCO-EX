"""Multi-pass local orchestration with independent verification."""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Mapping, Protocol
from uuid import uuid4

from .context_manager import ActiveResourceContext, WorkingSet
from .models import (
    AcceptanceContract,
    DeepRunRecord,
    DeepRunState,
    HardwareProfile,
    LocalTaskKind,
    ModelRoutingDecision,
    OperationalProfile,
    TaskResourceDemand,
)
from .resource_manager import select_operational_profile


class StructuredLocalProvider(Protocol):
    def generate_structured(
        self,
        prompt: str,
        runtime_options: Mapping[str, int | float] | None = None,
    ) -> str: ...


class ResourceManagerLike(Protocol):
    def refresh(
        self, *, task_demand: TaskResourceDemand | None = None
    ) -> HardwareProfile: ...


class ModelRouterLike(Protocol):
    def route(
        self,
        demand: TaskResourceDemand,
        profile: OperationalProfile,
        hardware: HardwareProfile | None = None,
    ) -> ModelRoutingDecision: ...


class DeepLocalOrchestrator:
    """Planner, verifier and critic are separate calls and evidence contexts."""

    def __init__(
        self,
        provider_factory: Any,
        resource_manager: ResourceManagerLike,
        model_router: ModelRouterLike,
        context: ActiveResourceContext,
        state_dir: Path = Path(".lco-state/local-intelligence/runs"),
    ) -> None:
        self.provider_factory = provider_factory
        self.resource_manager = resource_manager
        self.model_router = model_router
        self.context = context
        self.state_dir = state_dir

    def run(
        self,
        objective: str,
        acceptance: AcceptanceContract,
        *,
        requested_profile: OperationalProfile | None = None,
        execute: Any | None = None,
    ) -> DeepRunRecord:
        acceptance.validate()
        profile = requested_profile or select_operational_profile(objective)
        hardware = self.resource_manager.refresh(
            task_demand=TaskResourceDemand(
                LocalTaskKind.TOOL_PLANNING,
                complexity=4 if profile is OperationalProfile.MAXIMUM_QUALITY else 2,
                input_characters=len(objective),
            )
        )
        working_set = self.context.select(
            objective,
            max_records=20 if profile is OperationalProfile.MAXIMUM_QUALITY else 10,
            max_characters=(
                16_000
                if profile is OperationalProfile.MAXIMUM_QUALITY
                and not hardware.gpus
                else 28_000
                if profile is OperationalProfile.MAXIMUM_QUALITY
                else 14_000
            ),
        )
        decision = self.model_router.route(
            TaskResourceDemand(
                LocalTaskKind.TOOL_PLANNING,
                complexity=4 if profile is OperationalProfile.MAXIMUM_QUALITY else 2,
                input_characters=working_set.total_characters,
                file_count=len(working_set.evidence),
                expected_output_tokens=500,
            ),
            profile,
            hardware,
        )
        record = DeepRunRecord(
            run_id=f"lir-{uuid4().hex}",
            objective=objective,
            profile=profile,
            state=DeepRunState.PLANNING,
            acceptance=acceptance,
            started_at=datetime.now(UTC).isoformat(),
            updated_at=datetime.now(UTC).isoformat(),
        )
        self._save(record)
        try:
            planner = self._invoke_role(
                decision,
                "PLANNER",
                self._planner_prompt(objective, acceptance, working_set),
                record,
            )
        except RuntimeError as exc:
            record.errors.append(str(exc)[:1000])
            record.state = DeepRunState.BLOCKED
            self._save(record)
            return record
        record.outputs.append({"role": "PLANNER", "value": planner})
        record.current_role = "EXECUTOR"
        record.state = DeepRunState.EXECUTING
        self._save(record)
        execution = execute(planner) if execute is not None else {
            "status": "PROPOSED",
            "evidence": [],
            "note": "no operational executor was authorized",
        }
        record.outputs.append({"role": "EXECUTOR", "value": execution})
        record.evidence.extend(str(item) for item in execution.get("evidence", ()))
        for attempt in range(1, acceptance.max_attempts + 1):
            record.attempt = attempt
            record.current_role = "VERIFIER"
            record.state = DeepRunState.VERIFYING
            self._save(record)
            try:
                verifier = self._invoke_role(
                    decision,
                    "VERIFIER",
                    self._verifier_prompt(
                        objective, acceptance, working_set, execution
                    ),
                    record,
                )
            except RuntimeError as exc:
                record.errors.append(str(exc)[:1000])
                record.state = DeepRunState.BLOCKED
                self._save(record)
                return record
            record.outputs.append({"role": "VERIFIER", "value": verifier})
            verified = (
                str(verifier.get("decision", "")).upper() == "PASS"
                and bool(verifier.get("evidence_checked"))
            )
            if not verified:
                record.errors.append(str(verifier.get("reason", "verification failed"))[:1000])
                if attempt < acceptance.max_attempts and execute is not None:
                    record.state = DeepRunState.RETRYING
                    self._save(record)
                    execution = execute(
                        {
                            **planner,
                            "verification_feedback": verifier,
                            "attempt": attempt + 1,
                        }
                    )
                    record.outputs.append({"role": "EXECUTOR", "value": execution})
                    record.evidence.extend(
                        str(item) for item in execution.get("evidence", ())
                    )
                    continue
                record.state = DeepRunState.BLOCKED
                self._save(record)
                return record
            if profile is OperationalProfile.MAXIMUM_QUALITY:
                record.current_role = "CRITIC"
                record.state = DeepRunState.CRITIQUING
                self._save(record)
                try:
                    critic = self._invoke_role(
                        decision,
                        "CRITIC",
                        self._critic_prompt(
                            objective, acceptance, execution, verifier
                        ),
                        record,
                    )
                except RuntimeError as exc:
                    record.errors.append(str(exc)[:1000])
                    record.state = DeepRunState.BLOCKED
                    self._save(record)
                    return record
                record.outputs.append({"role": "CRITIC", "value": critic})
                if str(critic.get("decision", "")).upper() != "PASS":
                    record.errors.append(str(critic.get("reason", "critic rejected result"))[:1000])
                    if attempt < acceptance.max_attempts and execute is not None:
                        record.state = DeepRunState.RETRYING
                        execution = execute(
                            {
                                **planner,
                                "critic_feedback": critic,
                                "attempt": attempt + 1,
                            }
                        )
                        continue
                    record.state = DeepRunState.BLOCKED
                    self._save(record)
                    return record
            record.state = DeepRunState.VERIFIED_COMPLETE
            record.current_role = ""
            self._save(record)
            return record
        record.state = DeepRunState.FAILED
        self._save(record)
        return record

    def _invoke_role(
        self,
        decision: ModelRoutingDecision,
        role: str,
        prompt: str,
        record: DeepRunRecord,
    ) -> dict[str, Any]:
        candidates = (decision.selected_model, *decision.fallback_models)
        last_error: Exception | None = None
        for index, model in enumerate(dict.fromkeys(candidates)):
            provider = self.provider_factory(model, decision.options)
            try:
                payload = self._call(
                    provider,
                    role,
                    prompt,
                    decision.options.provider_options(),
                )
                if index:
                    record.outputs.append(
                        {
                            "role": "RESOURCE_RECOVERY",
                            "action": "provider_substitution",
                            "model_alias": "LCO AI",
                            "attempt": index + 1,
                        }
                    )
                return payload
            except Exception as exc:
                last_error = exc
                record.errors.append(
                    f"{role} attempt {index + 1}: {type(exc).__name__}: {str(exc)[:300]}"
                )
                self._save(record)
        raise RuntimeError(
            f"{role} failed on all compatible local models: {last_error}"
        ) from last_error

    @staticmethod
    def _call(
        provider: StructuredLocalProvider,
        role: str,
        prompt: str,
        options: Mapping[str, int | float],
    ) -> dict[str, Any]:
        raw = provider.generate_structured(prompt, options)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"{role} returned invalid structured output") from exc
        if not isinstance(payload, dict):
            raise RuntimeError(f"{role} returned a non-object result")
        payload["role"] = role
        return payload

    @staticmethod
    def _planner_prompt(
        objective: str, acceptance: AcceptanceContract, context: WorkingSet
    ) -> str:
        evidence = [
            {
                "id": item.chunk.chunk_id,
                "path": item.chunk.path,
                "lines": [item.chunk.start_line, item.chunk.end_line],
                "excerpt": item.chunk.excerpt,
            }
            for item in context.evidence
        ]
        return json.dumps(
            {
                "role": "PLANNER",
                "objective": objective,
                "acceptance": {
                    "criteria": acceptance.criteria,
                    "required_evidence": acceptance.required_evidence,
                },
                "evidence": evidence,
                "instruction": "Compare minimum, robust and extensible strategies. Return one JSON object with strategy, plan, proposed_actions, risks and citations. Do not claim completion.",
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _verifier_prompt(
        objective: str,
        acceptance: AcceptanceContract,
        context: WorkingSet,
        execution: dict[str, Any],
    ) -> str:
        sources = [
            {
                "id": item.chunk.chunk_id,
                "path": item.chunk.path,
                "digest": item.chunk.digest,
                "original_verified": item.original_verified,
            }
            for item in context.evidence
        ]
        return json.dumps(
            {
                "role": "VERIFIER",
                "objective": objective,
                "criteria": acceptance.criteria,
                "required_evidence": acceptance.required_evidence,
                "execution_evidence": execution,
                "original_sources": sources,
                "instruction": "Independently verify evidence. Return decision PASS or REJECT, evidence_checked list, omissions, counterexamples and reason. Never accept the executor's success statement as proof.",
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _critic_prompt(
        objective: str,
        acceptance: AcceptanceContract,
        execution: dict[str, Any],
        verifier: dict[str, Any],
    ) -> str:
        return json.dumps(
            {
                "role": "CRITIC",
                "objective": objective,
                "criteria": acceptance.criteria,
                "execution": execution,
                "verification": verifier,
                "instruction": "Search for edge cases, regressions and a materially better solution. Return decision PASS or REJECT, reason, missing_tests and robustness_findings.",
            },
            ensure_ascii=False,
        )

    def _save(self, record: DeepRunRecord) -> None:
        record.updated_at = datetime.now(UTC).isoformat()
        self.state_dir.mkdir(parents=True, exist_ok=True)
        target = self.state_dir / f"{record.run_id}.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(record.as_dict(), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temporary, target)
