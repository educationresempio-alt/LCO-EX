"""Deterministic human-interaction evaluation for assistant conversations."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from itertools import product
from typing import Callable, Iterable


class HumanProfile(StrEnum):
    BEGINNER = "principiante"
    EXPERT = "esperto"
    AMBIGUOUS = "ambiguo"
    IMPATIENT = "impaziente"
    INDECISIVE = "indeciso"
    INTERRUPTING = "interrompe"


@dataclass(frozen=True)
class InteractionScenario:
    scenario_id: str
    profile: HumanProfile
    objective: str
    turns: tuple[str, ...]
    expected_relations: tuple[str, ...] = ()


@dataclass(frozen=True)
class InteractionEvaluation:
    scenario_id: str
    completed: bool
    comprehension: float
    coherence: float
    task_retention: float
    unnecessary_questions: int
    repetitions: int
    technical_output_exposed: bool
    score: float
    observations: tuple[str, ...]


class HumanInteractionLab:
    """Runs repeatable language and multi-turn tests without pretending to be a human."""

    _TECHNICAL = ("traceback", "execution failed", "payload", "none", '"intent"', "worker=")

    def language_variants(self, minimum: int = 100) -> tuple[str, ...]:
        verbs = ("crea", "prepara", "fammi", "avvia", "controlla")
        objects = ("una cartella", "un esempio", "un progetto", "una ricerca", "un riepilogo")
        tones = ("per favore", "adesso", "quando puoi", "e poi continua", "senza perdere il contesto")
        variants = tuple(" ".join(parts) for parts in product(verbs, objects, tones))
        return variants[: max(minimum, 0)]

    def multi_turn_scenarios(self, minimum: int = 30) -> tuple[InteractionScenario, ...]:
        followups = (
            ("cosa puoi fare realmente?", "fammi un esempio", "spiegami meglio"),
            ("crea un progetto", "cosa significa risorsa?", "creala", "procedi"),
            ("controlla questa cartella", "la prima", "continua"),
            ("apri una ricerca", "cambia argomento", "torna a quella di prima"),
            ("prepara un file", "anzi cambia nome", "va bene", "annulla"),
        )
        profiles = tuple(HumanProfile)
        scenarios: list[InteractionScenario] = []
        index = 1
        while len(scenarios) < minimum:
            profile = profiles[(index - 1) % len(profiles)]
            turns = followups[(index - 1) % len(followups)]
            scenarios.append(InteractionScenario(f"HIL-{index:03d}", profile, turns[0], turns))
            index += 1
        return tuple(scenarios)

    def evaluate(
        self,
        scenario: InteractionScenario,
        responder: Callable[[str], str],
    ) -> InteractionEvaluation:
        answers = tuple(responder(turn).strip() for turn in scenario.turns)
        nonempty = sum(bool(answer) for answer in answers)
        repetitions = len(answers) - len(set(answer.casefold() for answer in answers if answer))
        exposed = any(marker in answer.casefold() for answer in answers for marker in self._TECHNICAL)
        completion = nonempty == len(answers) and not exposed
        comprehension = nonempty / max(1, len(answers))
        coherence = max(0.0, 1.0 - repetitions / max(1, len(answers)))
        retention = 1.0 if completion and repetitions == 0 else 0.5 if completion else 0.0
        unnecessary = sum(answer.endswith("?") for answer in answers)
        score = max(
            0.0,
            min(1.0, (comprehension + coherence + retention) / 3 - unnecessary * 0.03),
        )
        observations: list[str] = []
        if repetitions:
            observations.append("Risposta ripetuta")
        if exposed:
            observations.append("Output tecnico esposto")
        if not completion:
            observations.append("Scenario non completato")
        return InteractionEvaluation(
            scenario.scenario_id,
            completion,
            comprehension,
            coherence,
            retention,
            unnecessary,
            repetitions,
            exposed,
            score,
            tuple(observations),
        )

    def run(
        self,
        scenarios: Iterable[InteractionScenario],
        responder_factory: Callable[[InteractionScenario], Callable[[str], str]],
    ) -> tuple[InteractionEvaluation, ...]:
        return tuple(self.evaluate(item, responder_factory(item)) for item in scenarios)


__all__ = [
    "HumanInteractionLab",
    "HumanProfile",
    "InteractionEvaluation",
    "InteractionScenario",
]
