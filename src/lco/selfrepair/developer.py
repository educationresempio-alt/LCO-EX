"""Structured Developer Agent diagnostic adapter for the existing coding provider."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from lco.coding.provider import CodingProvider

from .core import DiagnosticBundle, RepairProposal, StructuredPatch, redact_text


class DeveloperRepairAdapter:
    """Ask Qwen Code for a JSON proposal; never apply model prose."""

    def build_prompt(self, bundle: DiagnosticBundle) -> str:
        return (
            "You are LCO Developer Agent. Return only valid JSON for a structured repair proposal. "
            "Do not return markdown, shell commands, or a free-form patch. The patch must contain an "
            "exact file_path, old_string and new_string. Do not modify protected paths.\n"
            + bundle.prompt()
        )

    @staticmethod
    def parse_proposal(raw: str, *, error_id: str) -> RepairProposal | None:
        try:
            payload: Any = json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

        # Qwen Code's JSON output is an event array.  Only parse JSON carried
        # by a final assistant text event; tool metadata and free-form text are
        # never treated as a patch.  This keeps the structured-edit boundary
        # strict while accepting the official non-interactive envelope.
        candidates: list[Any] = [payload]
        if isinstance(payload, list):
            for event in reversed(payload):
                if not isinstance(event, dict):
                    continue
                message = event.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                if isinstance(content, list):
                    for item in reversed(content):
                        if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                            try:
                                candidates.append(json.loads(item["text"]))
                            except (TypeError, ValueError, json.JSONDecodeError):
                                continue
                elif isinstance(content, str):
                    try:
                        candidates.append(json.loads(content))
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue
                if isinstance(event.get("text"), str):
                    try:
                        candidates.append(json.loads(event["text"]))
                    except (TypeError, ValueError, json.JSONDecodeError):
                        continue

        selected: dict[str, Any] | None = None
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            nested = candidate.get("proposal")
            if isinstance(nested, dict):
                candidate = nested
            patch_candidate = candidate.get("structured_patch")
            if not isinstance(patch_candidate, dict):
                patch_candidate = candidate.get("patch")
            if isinstance(patch_candidate, dict):
                selected = dict(candidate)
                selected["structured_patch"] = patch_candidate
                break
        if selected is None:
            return None
        payload = selected
        patch_payload = payload.get("structured_patch")
        if not isinstance(patch_payload, dict):
            return None
        required = ("file_path", "old_string", "new_string")
        if any(not isinstance(patch_payload.get(key), str) for key in required):
            return None
        try:
            patch = StructuredPatch(**{key: patch_payload[key] for key in ("file_path", "old_string", "new_string")}, operation_type=str(patch_payload.get("operation_type", "replace_exact")), expected_sha256_before=str(patch_payload.get("expected_sha256_before", "")), expected_sha256_after=str(patch_payload.get("expected_sha256_after", "")))
            return RepairProposal(
                proposal_id=str(payload.get("proposal_id", "")) or f"proposal-{error_id}",
                error_id=str(payload.get("error_id", error_id)),
                root_cause=redact_text(str(payload.get("root_cause", ""))),
                confidence=float(payload.get("confidence", 0.0)),
                files_to_read=tuple(str(item) for item in payload.get("files_to_read", ())),
                files_to_modify=tuple(str(item) for item in payload.get("files_to_modify", ())),
                operation_type=str(payload.get("operation_type", "structured_edit")),
                structured_patch=patch,
                tests_to_run=tuple(str(item) for item in payload.get("tests_to_run", ())),
                expected_effect=redact_text(str(payload.get("expected_effect", ""))),
                risks=tuple(redact_text(str(item)) for item in payload.get("risks", ())),
                rollback_plan=redact_text(str(payload.get("rollback_plan", ""))),
                requires_human_gate=bool(payload.get("requires_human_gate", True)),
                rationale_summary=redact_text(str(payload.get("rationale_summary", ""))),
            )
        except (TypeError, ValueError):
            return None

    def diagnose(self, provider: CodingProvider, bundle: DiagnosticBundle, workspace: str | Path, *, timeout_seconds: float = 120.0) -> tuple[RepairProposal | None, dict[str, Any]]:
        result = provider.run(self.build_prompt(bundle), Path(workspace), timeout_seconds=timeout_seconds, phase="diagnose", safe_mode=True)  # type: ignore[call-arg]
        proposal = self.parse_proposal(result.stdout, error_id=bundle.error.error_id if bundle.error else "")
        return proposal, {"provider": result.provider, "success": result.success, "exit_code": result.exit_code, "proposal_valid": proposal is not None, "error": redact_text(result.error or result.stderr[:500])}
