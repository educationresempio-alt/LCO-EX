from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.selfrepair import (
    DeveloperRepairAdapter,
    ErrorCategory,
    ErrorEvent,
    ExperienceKB,
    ExperienceRecord,
    ExperienceStatus,
    PatchApplier,
    RepairProposal,
    SelfRepairEngine,
    StructuredPatch,
    fingerprint_error,
)


def test_error_fingerprint_is_normalized_and_redacted() -> None:
    first = fingerprint_error("tool_failure", "TimeoutError", "token=secret-123 request 42")
    second = fingerprint_error("TOOL_FAILURE", "TimeoutError", "token=other-secret request 99")
    assert first == second
    event = ErrorEvent.from_exception(RuntimeError("password=hunter2"), category=ErrorCategory.PROVIDER_FAILURE)
    assert "hunter2" not in event.redacted_message
    assert event.normalized_signature


def test_experience_kb_retrieves_only_verified_and_invalidates(tmp_path: Path) -> None:
    kb = ExperienceKB(tmp_path / "experiences.json")
    event = ErrorEvent.from_exception(ValueError("bad parser"), category=ErrorCategory.PARSER_FAILURE)
    record = kb.add(ExperienceRecord(error_signature=event.normalized_signature, title="parser fix"))
    assert kb.retrieve(event) == []
    kb.promote_verified(record.experience_id, evidence_paths=("test.log",))
    assert kb.retrieve(event)[0].status == ExperienceStatus.VERIFIED
    kb.invalidate(record.experience_id, "site structure changed")
    assert kb.retrieve(event) == []
    assert json.loads((tmp_path / "experiences.json").read_text(encoding="utf-8"))["experiences"][0]["status"] == "INVALID"


def test_experience_kb_marks_corruption_without_executing_data(tmp_path: Path) -> None:
    path = tmp_path / "experiences.json"
    path.write_text("{not-json", encoding="utf-8")
    kb = ExperienceKB(path)
    assert kb.corrupted is True
    assert kb.records() == ()


def test_structured_patch_apply_rollback_and_confinement(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")
    applier = PatchApplier(tmp_path)
    operation = "op-1"
    outcome = applier.apply(StructuredPatch("app.py", "return a - b", "return a + b"), operation_id=operation)
    assert outcome["status"] == "APPLIED"
    assert target.read_text(encoding="utf-8") == "return a + b\n"
    restored = applier.rollback(operation)
    assert restored["status"] == "ROLLED_BACK"
    assert target.read_text(encoding="utf-8") == "return a - b\n"
    with pytest.raises(PermissionError):
        applier.resolve_authorized("..\\outside.txt")
    with pytest.raises(PermissionError):
        applier.resolve_authorized(tmp_path / "surf-agent" / "protected.txt")


def test_self_repair_promotes_and_reuses_verified_experience(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")
    engine = SelfRepairEngine(tmp_path, tmp_path / "experiences.json")
    first_error = engine.record_error(ValueError("edit failed"), category=ErrorCategory.CODE_FAILURE)
    patch = StructuredPatch("app.py", "return a - b", "return a + b")
    experience = engine.propose_experience(first_error, patch, title="Fix arithmetic", root_cause="wrong operator", tests=("test_app.py",))
    proposal = RepairProposal(error_id=first_error.error_id, structured_patch=patch, requires_human_gate=False)
    first = engine.apply_proposal(first_error, proposal, verifier=lambda: "+" in target.read_text(encoding="utf-8"), regression=lambda: True, experience=experience)
    assert first.status == "VERIFIED"
    assert engine.kb.retrieve(first_error)
    target.write_text("return a - b\n", encoding="utf-8")
    second_error = engine.record_error(ValueError("edit failed"), category=ErrorCategory.CODE_FAILURE)
    second = engine.reuse_verified(second_error, proposal_factory=lambda record: RepairProposal(error_id=second_error.error_id, structured_patch=record.patch, requires_human_gate=False), verifier=lambda: "+" in target.read_text(encoding="utf-8"), regression=lambda: True)
    assert second.status == "VERIFIED"
    assert second.experience_id == experience.experience_id


def test_failed_verifier_rolls_back_and_does_not_promote(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("bad\n", encoding="utf-8")
    engine = SelfRepairEngine(tmp_path, tmp_path / "experiences.json")
    error = engine.record_error(ValueError("test failed"), category=ErrorCategory.TEST_FAILURE)
    patch = StructuredPatch("app.py", "bad", "still-bad")
    experience = engine.propose_experience(error, patch, title="bad fix", root_cause="unknown")
    result = engine.apply_proposal(error, RepairProposal(error_id=error.error_id, structured_patch=patch), verifier=lambda: False, regression=lambda: False, experience=experience)
    assert result.status == "REJECTED"
    assert result.rolled_back
    assert target.read_text(encoding="utf-8") == "bad\n"
    assert engine.kb.get(experience.experience_id).status == ExperienceStatus.CANDIDATE


def test_developer_adapter_accepts_only_structured_json() -> None:
    raw = json.dumps({"error_id": "error-1", "root_cause": "wrong operator", "confidence": 0.9, "structured_patch": {"file_path": "app.py", "old_string": "-", "new_string": "+"}, "tests_to_run": ["pytest"], "rationale_summary": "exact replacement"})
    proposal = DeveloperRepairAdapter.parse_proposal(raw, error_id="error-1")
    assert proposal is not None
    assert proposal.structured_patch is not None
    assert DeveloperRepairAdapter.parse_proposal("```python\nreturn a + b\n```", error_id="error-1") is None


def test_developer_adapter_parses_qwen_json_event_envelope() -> None:
    proposal = {
        "error_id": "error-1",
        "root_cause": "wrong selector",
        "confidence": 0.9,
        "structured_patch": {"file_path": "app.py", "old_string": "-", "new_string": "+"},
        "tests_to_run": ["pytest"],
    }
    raw = json.dumps([
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": json.dumps(proposal)}]}},
    ])
    parsed = DeveloperRepairAdapter.parse_proposal(raw, error_id="error-1")
    assert parsed is not None
    assert parsed.structured_patch is not None
    assert parsed.structured_patch.file_path == "app.py"


def test_external_project_is_protected_inside_workspace(tmp_path, monkeypatch):
    folder = tmp_path / "external"
    monkeypatch.setenv("LCO_IFEP_ROOT", str(folder))
    with pytest.raises(PermissionError):
        PatchApplier(tmp_path).resolve_authorized(folder / "example.txt")
