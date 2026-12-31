"""Typed multi-turn conversation contracts for LCO AI."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Iterable
from uuid import uuid4


class TaskRelation(StrEnum):
    NEW_TASK = "NEW_TASK"
    SAME_TASK = "SAME_TASK"
    RELATED_FOLLOWUP = "RELATED_FOLLOWUP"
    ANSWER_TO_PENDING_QUESTION = "ANSWER_TO_PENDING_QUESTION"
    INFORMATIONAL_QUESTION = "INFORMATIONAL_QUESTION"
    CONFIRMATION = "CONFIRMATION"
    CORRECTION = "CORRECTION"
    CANCEL_CURRENT_TASK = "CANCEL_CURRENT_TASK"
    RESUME_PREVIOUS_TASK = "RESUME_PREVIOUS_TASK"
    GENERAL_CHAT = "GENERAL_CHAT"


@dataclass
class PendingQuestion:
    question_id: str
    conversation_id: str
    related_task_id: str
    original_question: str
    expected_answer_type: str
    allowed_answers: tuple[str, ...] = ()
    choices: tuple[str, ...] = ()
    missing_field: str = ""
    referenced_object: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    resolved: bool = False
    resolved_value: str = ""
    suspended_by_information_question: bool = False
    resume_after_answer: bool = True

    @classmethod
    def create(
        cls,
        *,
        conversation_id: str,
        related_task_id: str,
        question: str,
        missing_field: str = "",
        referenced_object: str = "",
        choices: Iterable[str] = (),
    ) -> "PendingQuestion":
        normalized_choices = tuple(str(item).strip() for item in choices if str(item).strip())
        return cls(
            question_id=uuid4().hex,
            conversation_id=conversation_id,
            related_task_id=related_task_id,
            original_question=question.strip(),
            expected_answer_type="choice" if normalized_choices else "confirmation_or_text",
            allowed_answers=("sì", "no", "creala", "seleziona", "annulla"),
            choices=normalized_choices,
            missing_field=missing_field,
            referenced_object=referenced_object,
        )

    def as_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, object]) -> "PendingQuestion":
        allowed_raw = payload.get("allowed_answers", ())
        choices_raw = payload.get("choices", ())
        allowed = allowed_raw if isinstance(allowed_raw, (list, tuple)) else ()
        choices = choices_raw if isinstance(choices_raw, (list, tuple)) else ()
        return cls(
            question_id=str(payload.get("question_id", uuid4().hex)),
            conversation_id=str(payload.get("conversation_id", "")),
            related_task_id=str(payload.get("related_task_id", "")),
            original_question=str(payload.get("original_question", "")),
            expected_answer_type=str(payload.get("expected_answer_type", "confirmation_or_text")),
            allowed_answers=tuple(str(item) for item in allowed if str(item)),
            choices=tuple(str(item) for item in choices if str(item)),
            missing_field=str(payload.get("missing_field", "")),
            referenced_object=str(payload.get("referenced_object", "")),
            created_at=str(payload.get("created_at", datetime.now(UTC).isoformat())),
            resolved=bool(payload.get("resolved", False)),
            resolved_value=str(payload.get("resolved_value", "")),
            suspended_by_information_question=bool(payload.get("suspended_by_information_question", False)),
            resume_after_answer=bool(payload.get("resume_after_answer", True)),
        )


@dataclass(frozen=True)
class TurnContext:
    conversation_id: str
    turn_id: str
    request_id: str
    assistant_id: str
    timestamp: str
    original_text: str
    task_relation: TaskRelation
    active_task_id: str = ""
    pending_question_id: str = ""
    active_resource: str = ""
    referenced_object: str = ""


class TaskRelationResolver:
    """Classify a turn using state and linguistic evidence, never a single keyword."""

    _YES = {"sì", "si", "ok", "va bene", "creala", "procedi", "fallo", "usa questa"}
    _NO = {"no", "annulla", "lascia stare", "non farlo"}
    _FOLLOW_UP = {
        "fammi un esempio",
        "spiegami meglio",
        "fammi vedere",
        "come verifichi il risultato",
        "quella",
        "quello",
        "la prima",
        "il primo",
        "continua",
        "procedi",
        "usa questa",
        "usa quella",
        "questa",
        "l'altra",
        "riprova",
        "torna indietro",
        "vai avanti",
    }
    _GENERAL = ("ciao", "salve", "come stai", "chi sei", "cosa sai fare", "cosa puoi fare")
    _NEW_ACTION = (
        "crea ",
        "apri ",
        "aprimi ",
        "controlla ",
        "cerca ",
        "analizza ",
        "correggi ",
        "avvia ",
    )

    def resolve(
        self,
        message: str,
        *,
        active_task_id: str = "",
        pending_question: PendingQuestion | None = None,
        active_resource: str = "",
        previous_answer: str = "",
    ) -> TaskRelation:
        text = " ".join(message.casefold().strip().split())
        if not text:
            return TaskRelation.SAME_TASK if active_task_id else TaskRelation.GENERAL_CHAT
        if text.startswith(("cosa significa", "che significa", "spiegami cos", "cosa vuol dire")):
            return TaskRelation.INFORMATIONAL_QUESTION
        if text.startswith(("anzi", "correggo", "cambia ", "no, ", "no ")):
            return TaskRelation.CORRECTION
        if text in {"annulla", "ferma", "stop", "lascia stare"}:
            return TaskRelation.CANCEL_CURRENT_TASK
        if text in {"riprendi", "continua da dove eri rimasto", "torna al lavoro"}:
            return TaskRelation.RESUME_PREVIOUS_TASK
        if pending_question is not None and not pending_question.resolved:
            if (
                text in self._YES
                or text in self._NO
                or self._matches_choice(text, pending_question.choices)
                or self._answers_pending_question(text, pending_question)
            ):
                return TaskRelation.ANSWER_TO_PENDING_QUESTION
        if any(marker in text for marker in self._GENERAL) and not active_task_id:
            return TaskRelation.GENERAL_CHAT
        if any(text.startswith(item) for item in self._FOLLOW_UP) or self._has_reference(text):
            return TaskRelation.RELATED_FOLLOWUP if active_task_id or active_resource or previous_answer else TaskRelation.GENERAL_CHAT
        if previous_answer and self._is_contextual_question(text):
            return TaskRelation.RELATED_FOLLOWUP
        if any(text.startswith(marker) for marker in self._NEW_ACTION):
            return TaskRelation.NEW_TASK
        if active_task_id:
            return TaskRelation.SAME_TASK
        return TaskRelation.NEW_TASK

    @staticmethod
    def _matches_choice(text: str, choices: tuple[str, ...]) -> bool:
        return any(text == choice.casefold() or text in choice.casefold() for choice in choices)

    @staticmethod
    def _answers_pending_question(text: str, pending: PendingQuestion) -> bool:
        """Recognise a contextual answer without reducing it to exact keywords."""
        question = pending.original_question.casefold()
        tokens = set(text.replace("?", "").replace(".", "").split())
        creation = bool(tokens & {"crea", "creala", "crealo", "nuova", "nuovo"})
        selection = bool(tokens & {"seleziona", "scegli", "usa", "quella", "questa"})
        naming = text.startswith(("chiamala ", "chiamalo ", "nominala ", "nominalo "))
        asks_creation = any(marker in question for marker in ("crei", "creare", "nuova cartella"))
        asks_selection = any(marker in question for marker in ("selezion", "quale", "scegli"))
        asks_confirmation = any(marker in question for marker in ("conferma", "vuoi procedere"))
        return naming or (creation and asks_creation) or (selection and (asks_creation or asks_selection or asks_confirmation))

    @staticmethod
    def _has_reference(text: str) -> bool:
        tokens = set(text.replace("?", "").replace(".", "").split())
        return bool(tokens & {"quello", "quella", "questo", "questa", "altra", "prima", "secondo", "sopra", "meglio"})

    @staticmethod
    def _is_contextual_question(text: str) -> bool:
        interrogatives = (
            "come ",
            "cosa ",
            "che cosa ",
            "perché ",
            "perche ",
            "quando ",
            "dove ",
            "quale ",
            "quali ",
        )
        return text.endswith("?") or text.startswith(interrogatives)
