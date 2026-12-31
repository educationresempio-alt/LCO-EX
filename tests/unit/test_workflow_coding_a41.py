from __future__ import annotations

from pathlib import Path

from lco.coding.provider import CodingResult
from lco.workflows import GovernedCodingWorkflowTools, WorkflowEngine, workflow_templates


class _StructuredProvider:
    def __init__(self) -> None:
        self.native_calls = 0
        self.structured_calls = 0

    def run(
        self,
        prompt: str,
        workspace: Path,
        *,
        timeout_seconds: float = 120.0,
        phase: str = "analyze",
    ) -> CodingResult:
        del prompt, workspace, timeout_seconds
        self.native_calls += 1
        return CodingResult("fake-qwen", phase, True, 0, "no edit", "", 1.0)

    def structured_edit(
        self,
        workspace: Path,
        file_path: str | Path,
        old_string: str,
        new_string: str,
        *,
        prompt: str = "",
        timeout_seconds: float = 120.0,
    ) -> CodingResult:
        del prompt, timeout_seconds
        self.structured_calls += 1
        target = Path(file_path)
        if not target.is_absolute():
            target = workspace / target
        current = target.read_text(encoding="utf-8")
        target.write_text(current.replace(old_string, new_string, 1), encoding="utf-8")
        return CodingResult(
            "fake-qwen",
            "modify",
            True,
            0,
            "edited",
            "",
            1.0,
            (str(target),),
            edit_strategy="STRUCTURED_EDIT",
        )


def _coding_definition():
    return next(item for item in workflow_templates() if item.workflow_id == "code-edit-test")


def test_code_edit_workflow_executes_structured_fallback_and_real_tests(
    tmp_path: Path,
) -> None:
    (tmp_path / "app.py").write_text(
        "def somma(a, b):\n    return a - b\n",
        encoding="utf-8",
    )
    (tmp_path / "test_app.py").write_text(
        "from app import somma\n\n\ndef test_somma():\n    assert somma(2, 3) == 5\n",
        encoding="utf-8",
    )
    provider = _StructuredProvider()
    tools = GovernedCodingWorkflowTools(tmp_path, lambda: provider)
    engine = WorkflowEngine(tmp_path, state_dir=tmp_path / ".state")
    engine.register_handler("structured_edit", tools.structured_edit)
    engine.register_handler("test", tools.test)
    engine.register(_coding_definition())

    run = engine.run(
        "code-edit-test",
        {
            "workspace": str(tmp_path),
            "objective": "Correggi la somma e verifica i test.",
            "file_path": "app.py",
            "old_string": "return a - b",
            "new_string": "return a + b",
            "test_paths": ["test_app.py"],
        },
        approval=True,
        provider="qwen-code",
        model="qwen3-coder:30b",
    )

    assert run.status.value == "COMPLETED"
    assert run.outputs["code"]["edit_strategy"] == "STRUCTURED_EDIT"
    assert run.outputs["test"]["passed"] is True
    assert provider.native_calls == 1
    assert provider.structured_calls == 1
    assert "return a + b" in (tmp_path / "app.py").read_text(encoding="utf-8")
    assert engine.artifacts_for(run.run_id)


def test_code_edit_workflow_rejects_workspace_escape(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    provider = _StructuredProvider()
    tools = GovernedCodingWorkflowTools(workspace, lambda: provider)
    engine = WorkflowEngine(workspace, state_dir=workspace / ".state")
    engine.register_handler("structured_edit", tools.structured_edit)
    engine.register_handler("test", tools.test)
    engine.register(_coding_definition())

    run = engine.run(
        "code-edit-test",
        {
            "workspace": str(tmp_path),
            "objective": "Non uscire dal workspace.",
            "file_path": "outside.py",
            "old_string": "x",
            "new_string": "y",
        },
        approval=True,
    )

    assert run.status.value == "FAILED"
    assert "outside configured workspace" in run.error
    assert provider.native_calls == 0
    assert provider.structured_calls == 0
