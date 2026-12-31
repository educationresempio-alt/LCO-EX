from __future__ import annotations

from pathlib import Path

from lco.coding import CodingEditStrategy, CodingResult, EditStrategy


class _FakeEditProvider:
    def __init__(self, native_changes: bool = False) -> None:
        self.native_changes = native_changes
        self.native_calls = 0
        self.structured_calls = 0

    def run(self, prompt: str, workspace: Path, *, timeout_seconds: float = 120.0, phase: str = "analyze") -> CodingResult:
        self.native_calls += 1
        target = workspace / "app.py"
        if self.native_changes:
            target.write_text("return a + b\n", encoding="utf-8")
        return CodingResult("qwen-code", phase, self.native_changes, 0, "", "", 1.0)

    def structured_edit(self, workspace: Path, file_path: str | Path, old_string: str, new_string: str, *, prompt: str = "", timeout_seconds: float = 120.0) -> CodingResult:
        self.structured_calls += 1
        target = Path(file_path)
        target.write_text(target.read_text(encoding="utf-8").replace(old_string, new_string, 1), encoding="utf-8")
        return CodingResult("qwen-code-structured-edit", "modify", True, 0, "", "", 1.0, edit_strategy="STRUCTURED_EDIT")


def test_auto_uses_native_when_exact_postcondition_is_verified(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")
    provider = _FakeEditProvider(native_changes=True)
    outcome = CodingEditStrategy(provider).apply(tmp_path, target, "return a - b", "return a + b")
    assert outcome.success
    assert outcome.strategy is EditStrategy.NATIVE_EDIT
    assert provider.structured_calls == 0
    assert outcome.result.edit_strategy == "NATIVE_EDIT"


def test_auto_falls_back_after_native_postcondition_failure(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")
    provider = _FakeEditProvider()
    outcome = CodingEditStrategy(provider).apply(tmp_path, target, "return a - b", "return a + b")
    assert outcome.success
    assert outcome.strategy is EditStrategy.STRUCTURED_EDIT
    assert provider.native_calls == 1
    assert provider.structured_calls == 1
    assert target.read_text(encoding="utf-8") == "return a + b\n"


def test_native_strategy_does_not_fallback(tmp_path: Path) -> None:
    target = tmp_path / "app.py"
    target.write_text("return a - b\n", encoding="utf-8")
    provider = _FakeEditProvider()
    outcome = CodingEditStrategy(provider).apply(
        tmp_path, target, "return a - b", "return a + b", strategy=EditStrategy.NATIVE_EDIT
    )
    assert not outcome.success
    assert provider.structured_calls == 0
    assert target.read_text(encoding="utf-8") == "return a - b\n"


def test_strategy_rejects_path_traversal_and_missing_file(tmp_path: Path) -> None:
    provider = _FakeEditProvider()
    outside = CodingEditStrategy(provider).apply(tmp_path, Path("..") / "outside.py", "x", "y")
    missing = CodingEditStrategy(provider).apply(tmp_path, "missing.py", "x", "y")
    assert not outside.success
    assert "outside workspace" in outside.result.error
    assert not missing.success
    assert "does not exist" in missing.result.error
