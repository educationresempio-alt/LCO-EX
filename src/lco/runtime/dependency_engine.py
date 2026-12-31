from __future__ import annotations
from .backlog_engine import Problem

class RuntimeDependencyEngine:
    def order(self, problems: list[Problem]) -> tuple[str, ...]:
        edges = {p.problem_id: set(p.dependencies) for p in problems}
        for deps in edges.values():
            deps.intersection_update(edges)
        result: list[str] = []
        while edges:
            ready = sorted(k for k, v in edges.items() if not v)
            if not ready:
                raise ValueError("runtime backlog dependency cycle")
            result.extend(ready)
            for key in ready:
                edges.pop(key)
            for deps in edges.values():
                deps.difference_update(ready)
        return tuple(result)
