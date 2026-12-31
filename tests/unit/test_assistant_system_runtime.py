from __future__ import annotations

from pathlib import Path

from lco.agents import (
    AssistantIdentity,
    AssistantRuntime,
    HumanInteractionLab,
    LearningEvidence,
    MemoryKind,
    SkillDefinition,
    SkillStatus,
)
from lco.ai.conversation import ConversationIntent, ConversationOrchestrator
from lco.ai.turns import TaskRelation
from lco.automation import (
    AutomationDefinition,
    AutomationRunState,
    AutomationStep,
    AutomationStore,
    DeterministicAutomationExecutor,
)


def test_pending_information_question_preserves_task_then_confirmation_resolves_it(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    orchestrator = ConversationOrchestrator(workspace, state_dir=tmp_path / "state")

    first = orchestrator.ingest("Crea un sito vetrina per LCO")
    assert first.intent == ConversationIntent.CODING_TASK.value
    task_id = orchestrator.state().active_task_id
    second = orchestrator.ingest("cosa significa risorsa?")
    assert second.task_relation == TaskRelation.INFORMATIONAL_QUESTION.value
    assert orchestrator.state().active_task_id == task_id
    assert "risorsa" in second.summary.casefold()
    third = orchestrator.ingest("creala")
    assert third.task_relation == TaskRelation.ANSWER_TO_PENDING_QUESTION.value
    assert third.intent == ConversationIntent.CODING_TASK.value
    assert orchestrator.state().active_task_id == task_id


def test_pending_creation_answer_and_rename_stay_on_the_active_task(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    orchestrator = ConversationOrchestrator(workspace, state_dir=tmp_path / "state")

    first = orchestrator.ingest("crea un sito vetrina per LCO")
    task_id = orchestrator.state().active_task_id
    assert first.question
    create = orchestrator.ingest("crea una nuova cartella")
    assert create.task_relation == TaskRelation.ANSWER_TO_PENDING_QUESTION.value
    assert orchestrator.state().active_task_id == task_id
    rename = orchestrator.ingest("chiamala Sito_LCO")
    assert rename.task_relation != TaskRelation.NEW_TASK.value
    assert orchestrator.state().active_task_id == task_id
    assert orchestrator.state().acquired_information.get("target_name") == "Sito_LCO"
    assert "conferma" in rename.question.casefold()
    assert any(str(item.get("selected", "")).endswith("Sito_LCO") for item in rename.resolved_resources.values() if isinstance(item, dict))
    proceed = orchestrator.ingest("procedi")
    assert proceed.task_relation == TaskRelation.ANSWER_TO_PENDING_QUESTION.value
    assert proceed.question == ""


def test_rename_then_pronoun_keeps_latest_target(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    orchestrator = ConversationOrchestrator(workspace, state_dir=tmp_path / "state")
    task = orchestrator.ingest("crea una cartella chiamata Progetto_LCO")
    task_id = orchestrator.state().active_task_id
    assert task.question
    corrected = orchestrator.ingest("anzi chiamala Sito_LCO")
    assert corrected.task_relation == TaskRelation.CORRECTION.value
    selected = orchestrator.ingest("usa quella")
    assert selected.task_relation == TaskRelation.ANSWER_TO_PENDING_QUESTION.value
    assert orchestrator.state().active_task_id == task_id
    assert orchestrator.state().acquired_information.get("target_name") == "Sito_LCO"
    assert any(str(item.get("selected", "")).endswith("Sito_LCO") for item in selected.resolved_resources.values() if isinstance(item, dict))


def test_general_chat_followups_are_contextual_and_not_repeated(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    orchestrator = ConversationOrchestrator(workspace, state_dir=tmp_path / "state")

    drafts = []
    active_task_ids = []
    for message in (
        "cosa puoi fare realmente?",
        "fammi un esempio",
        "spiegami meglio",
        "come verifichi il risultato?",
        "cosa fai quando qualcosa non funziona?",
    ):
        drafts.append(orchestrator.ingest(message))
        active_task_ids.append(orchestrator.state().active_task_id)
    answers = [draft.summary for draft in drafts]
    assert len({answer.casefold() for answer in answers}) == 5
    assert all(answer and "None" not in answer for answer in answers)
    assert not any(active_task_ids)
    assert all(not draft.proposed_actions for draft in drafts)
    assert drafts[-1].task_relation == "RELATED_FOLLOWUP"


def test_skill_learning_requires_repeated_verified_evidence_and_survives_restart(tmp_path: Path) -> None:
    identity = AssistantIdentity("assistant-a", "Assistente A", "Test")
    runtime = AssistantRuntime.open(tmp_path, identity)
    skill = SkillDefinition("skill-demo", identity.assistant_id, "Crea nota", "Crea una nota verificata", 1, SkillStatus.DRAFT, activation_conditions=["crea nota"])

    learned = runtime.learning.learn(
        skill,
        lambda _: LearningEvidence(True, 0.9, True, 2, ("sandbox PASS", "regressione PASS")),
    )
    assert learned.status is SkillStatus.ACTIVE
    reopened = AssistantRuntime.open(tmp_path, identity)
    assert reopened.capabilities.select("crea nota") is not None
    used = reopened.skills.record_outcome("skill-demo", success=True)
    assert used.uses == 3
    assert used.successes == 3
    assert AssistantRuntime.open(tmp_path, identity).skills.get("skill-demo").uses == 3  # type: ignore[union-attr]
    assert reopened.memory.list(MemoryKind.SKILL)
    rolled_back = reopened.skills.rollback("skill-demo")
    assert rolled_back.status is SkillStatus.ROLLED_BACK
    assert reopened.capabilities.select("crea nota") is None


def test_skill_is_rejected_without_verified_repetition_and_assistants_are_isolated(tmp_path: Path) -> None:
    first = AssistantRuntime.open(tmp_path, AssistantIdentity("a", "A", "Uno"))
    second = AssistantRuntime.open(tmp_path, AssistantIdentity("b", "B", "Due"))
    rejected = first.learning.learn(
        SkillDefinition("unsafe", "a", "Non verificata", "Solo un tentativo", 1, SkillStatus.DRAFT),
        lambda _: LearningEvidence(True, 0.95, True, 1),
    )
    assert rejected.status is SkillStatus.REJECTED
    assert second.skills.list() == ()
    assert second.memory.list() == ()


def test_memory_isolation_redaction_and_invalidation_survive_restart(tmp_path: Path) -> None:
    first = AssistantRuntime.open(tmp_path, AssistantIdentity("demo-a", "A", "Uno"))
    second = AssistantRuntime.open(tmp_path, AssistantIdentity("demo-b", "B", "Due"))
    record = first.memory.add(
        MemoryKind.PROCEDURAL,
        {"workspace": "demo", "api_token": "must-not-survive"},
        origin="unattended-certification",
        reliability=0.9,
    )
    assert record.content["api_token"] == "[REDACTED]"
    assert second.memory.list() == ()
    invalidated = first.memory.invalidate(record.memory_id)
    assert not invalidated.valid
    reopened = AssistantRuntime.open(tmp_path, first.identity)
    assert reopened.memory.list(MemoryKind.PROCEDURAL)[0].valid is False


def test_human_interaction_lab_generates_required_volume_and_detects_repetition() -> None:
    lab = HumanInteractionLab()
    assert len(lab.language_variants(100)) >= 100
    scenarios = lab.multi_turn_scenarios(30)
    assert len(scenarios) == 30
    result = lab.evaluate(scenarios[0], lambda _: "risposta identica")
    assert result.repetitions > 0
    assert result.score < 1.0


def test_automation_is_deterministic_and_does_not_consult_conversation_memory(tmp_path: Path) -> None:
    definition = AutomationDefinition(
        "auto-1",
        "Sequenza fissa",
        "manual",
        "",
        (),
        (AutomationStep("one", "record", {"value": 1}), AutomationStep("two", "record", {"value": 2})),
        0,
        10.0,
        "registro",
        "stop",
    )
    store = AutomationStore(tmp_path / "automations.json")
    store.save(definition)
    values: list[int] = []
    result = DeterministicAutomationExecutor().execute(
        store.list()[0],
        {"record": lambda payload: values.append(int(payload["value"]))},
        run_id="run-1",
    )
    assert result.state is AutomationRunState.COMPLETED
    assert values == [1, 2]
