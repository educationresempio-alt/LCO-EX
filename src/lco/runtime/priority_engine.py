from __future__ import annotations
from .backlog_engine import Problem

class RuntimePriorityEngine:
    def score(self, problem: Problem) -> float:
        raw = problem.product_value * .3 + problem.architecture_value * .25 + problem.technical_debt * .2 + problem.risk * .1 + problem.probability * .15
        return round(raw * (1 - problem.risk / 200), 4)
    def rank(self, problems: list[Problem]) -> list[Problem]:
        return sorted(problems, key=lambda p: (-self.score(p), p.estimated_cost, p.problem_id))
