"""Small DAG implementation used to order engineering problems."""
from __future__ import annotations


class DependencyGraphError(ValueError):
    pass


class DependencyGraph:
    def __init__(self) -> None:
        self._edges: dict[str, set[str]] = {}

    def add(self, node: str, dependencies: tuple[str, ...] = ()) -> None:
        self._edges.setdefault(node, set()).update(dependencies)
        for dependency in dependencies:
            self._edges.setdefault(dependency, set())
        if self.has_cycle():
            for dependency in dependencies:
                self._edges[node].discard(dependency)
            raise DependencyGraphError(f"cycle introduced by {node}")

    def has_cycle(self) -> bool:
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str) -> bool:
            if node in visiting:
                return True
            if node in visited:
                return False
            visiting.add(node)
            if any(visit(dep) for dep in self._edges.get(node, ())):
                return True
            visiting.remove(node)
            visited.add(node)
            return False

        return any(visit(node) for node in self._edges)

    def topological_order(self) -> tuple[str, ...]:
        if self.has_cycle():
            raise DependencyGraphError("graph contains a cycle")
        remaining = {node: set(deps) for node, deps in self._edges.items()}
        result: list[str] = []
        while remaining:
            ready = sorted(node for node, deps in remaining.items() if not deps)
            if not ready:
                raise DependencyGraphError("graph cannot be ordered")
            result.extend(ready)
            for node in ready:
                remaining.pop(node)
            for deps in remaining.values():
                deps.difference_update(ready)
        return tuple(result)
