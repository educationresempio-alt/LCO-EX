from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from unittest.mock import patch

from lco.gui.developer_agent_view import DeveloperAgentView
from lco.runtime import CodingAgentRuntime


class SequenceProvider:
    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)

    def generate(self, prompt: str) -> str:
        if not self.responses:
            raise AssertionError("no response left")
        return self.responses.pop(0)

    def generate_structured(self, prompt: str) -> str:
        return self.generate(prompt)


def _demo_repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    (root / "helper.py").write_text("def answer():\n    return 41\n", encoding="utf-8")
    (root / "main.py").write_text("from helper import answer\n", encoding="utf-8")
    (root / "test_helper.py").write_text(
        "from helper import answer\n\n\ndef test_answer():\n    assert answer() == 42\n",
        encoding="utf-8",
    )
    return root


def _provider() -> SequenceProvider:
    planner = json.dumps(
        {
            "action": {
                "action_id": "step-1",
                "kind": "modify_file",
                "target": "helper.py",
                "content": "def answer():\n    return 42\n",
                "rationale": "fix the failing demo test",
                "requested_tests": ["pytest"],
                "expected_postconditions": ["tests pass"],
                "requires_confirmation": True,
                "allowed_commands": ["pytest"],
            },
            "summary": "repair helper.py",
            "citations": ["helper.py", "test_helper.py"],
            "risks": ["single-file change"],
        }
    )
    executor = json.dumps(
        {
            "action": {
                "action_id": "step-1",
                "kind": "modify_file",
                "target": "helper.py",
                "content": "def answer():\n    return 42\n",
                "rationale": "fix the failing demo test",
                "requested_tests": ["pytest"],
                "requires_confirmation": True,
            },
            "summary": "rewrite helper.py",
        }
    )
    reviewer = json.dumps(
        {
            "approved": True,
            "status": "COMPLETE",
            "reason": "demo repo verified",
            "remaining_risks": [],
            "next_action": "",
        }
    )
    return SequenceProvider(planner, executor, reviewer)


def _gui_provider() -> SequenceProvider:
    return SequenceProvider(
        *(_provider().responses + _provider().responses),
    )


def test_developer_agent_view_smoke(tmp_path: Path, monkeypatch) -> None:
    workspace = _demo_repo(tmp_path)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=_gui_provider(),
        model="gemma3:12b",
        max_steps=3,
        retry_limit=1,
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    def factory(*args, **kwargs):
        return runtime

    monkeypatch.setattr("lco.gui.developer_agent_view.CodingAgentRuntime", factory)

    root = tk.Tk()
    root.withdraw()
    try:
        view = DeveloperAgentView(root, workspace)
        view.objective.set("fix failing helper test")
        view._analyze_worker()
        view._poll()
        assert "Analisi PASS" in view.status.get()
        assert "helper.py" in view.plan_box.get("1.0", "end")
        with patch("lco.gui.developer_agent_view.messagebox.askyesno", return_value=True):
            view.approve_diff()
        with patch.object(view, "_run_worker", return_value=None):
            view.start()
        execution_runtime = CodingAgentRuntime(
            workspace,
            state_dir=workspace / ".lco-state" / "coding-agent-exec",
            provider=_provider(),
            model="gemma3:12b",
            max_steps=3,
            retry_limit=1,
            allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
        )
        result = execution_runtime.run_cycle("fix failing helper test", approval=True)
        view._apply_result(result)
        assert "COMPLETE" in view.phase.get()
        assert "helper.py" in view.files_box.get(0, tk.END)
        assert "pytest" in "\n".join(view.tests_box.get(0, tk.END))
        assert "Nessun errore" in view.errors_box.get("1.0", "end")
    finally:
        root.destroy()
