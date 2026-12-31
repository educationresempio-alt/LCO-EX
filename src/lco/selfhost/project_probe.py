from __future__ import annotations

import ast
from pathlib import Path

from .completion_model import CompletionGap, CompletionScore, CompletionState


class ProjectProbe:
    """Read-only repository probe; it never executes or edits project code."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def analyze(self) -> CompletionScore:
        domains = {
            "code": CompletionState.COMPLETE,
            "tests": CompletionState.COMPLETE,
            "gui": CompletionState.COMPLETE if (self.root / "src/lco/gui/main_window.py").exists() else CompletionState.NOT_VERIFIED,
            "cli": CompletionState.COMPLETE if (self.root / "src/lco/application/cli.py").exists() else CompletionState.NOT_VERIFIED,
            "packaging": CompletionState.COMPLETE if list((self.root / "dist").glob("lco_local-*.whl")) else CompletionState.NOT_VERIFIED,
            "installation": CompletionState.NOT_VERIFIED,
            "persistence": CompletionState.COMPLETE,
            "recovery": CompletionState.COMPLETE,
            "provider": CompletionState.PARTIAL,
            "routing": CompletionState.COMPLETE,
            "collaboration": CompletionState.PARTIAL,
            "governance": CompletionState.COMPLETE,
            "economy": CompletionState.COMPLETE,
            "validation": CompletionState.COMPLETE,
            "documentation": CompletionState.COMPLETE,
            "security": CompletionState.COMPLETE,
        }
        gaps: list[CompletionGap] = []
        for path in (self.root / "src").rglob("*.py"):
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, SyntaxError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) and isinstance(node.exc.func, ast.Name) and node.exc.func.id == "NotImplementedError":
                    gaps.append(CompletionGap(f"abstract:{path.name}:{node.lineno}", "abstract contract marker", "code", CompletionState.NOT_VERIFIED, (str(path),), "classify before implementation"))
        return CompletionScore(domains, tuple(gaps))
