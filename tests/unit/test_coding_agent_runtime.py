from __future__ import annotations

import json
from pathlib import Path

import pytest

from lco.runtime import CodingAgentError, CodingAgentPhase, CodingAgentRuntime


class SequenceProvider:
    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    def generate(self, prompt: str) -> str:
        self.prompts.append(prompt)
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


def test_coding_agent_runtime_completes_demo_repo_cycle(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=_provider(),
        model="gemma3:12b",
        max_steps=3,
        retry_limit=1,
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    result = runtime.run_cycle("fix failing helper test", approval=True)

    assert result.status is CodingAgentPhase.COMPLETE
    assert (workspace / "helper.py").read_text(encoding="utf-8").strip().endswith("return 42")
    assert any("pytest" in str(item) for item in runtime.status()["tests"])
    assert runtime.status()["phase"] == "COMPLETE"
    assert runtime.status()["modified_files"] == ["helper.py"]
    assert runtime.status()["last_review"]["approved"] is True


def test_coding_agent_runtime_rejects_invalid_json_and_outside_workspace(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=SequenceProvider("{bad json"),
        model="gemma3:12b",
    )

    analysis = runtime.analyze("broken")
    assert not analysis.valid
    assert runtime.status()["phase"] == "BLOCKED"

    with pytest.raises(CodingAgentError):
        runtime.worker.run_allowed("pytest", ("..\\outside",))

    with pytest.raises(CodingAgentError):
        runtime.worker.apply_text_patch("..\\outside.py", "x = 1\n")


def test_coding_agent_runtime_pause_resume_and_rollback(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=_provider(),
        model="gemma3:12b",
        max_steps=2,
        retry_limit=1,
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    runtime.start("fix failing helper test")
    runtime.pause()
    assert runtime.status()["phase"] == "PAUSED"
    runtime.resume()
    assert runtime.status()["phase"] == "ANALYZE"
    runtime.run_cycle(approval=True)
    assert (workspace / "helper.py").read_text(encoding="utf-8").strip().endswith("return 42")
    runtime.rollback()
    assert (workspace / "helper.py").read_text(encoding="utf-8").strip().endswith("return 41")


def test_coding_agent_accepts_observed_allowed_alias_only_after_tests_pass(
    tmp_path: Path,
) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    provider.responses[-1] = json.dumps({"allowed": True})
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
        max_steps=2,
        retry_limit=1,
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    result = runtime.run_cycle("fix failing helper test", approval=True)

    assert result.status is CodingAgentPhase.COMPLETE
    assert runtime.status()["last_review"]["approved"] is True


def test_retry_feedback_is_injected_and_noop_patch_is_rejected(
    tmp_path: Path,
) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
    )
    runtime.state.last_review = {
        "approved": False,
        "reason": "add a boundary test",
        "remaining_risks": ["empty input"],
    }

    analysis = runtime.analyze("fix failing helper test")

    assert analysis.valid
    assert "previous_review" in provider.prompts[0]
    assert "empty input" in provider.prompts[0]
    with pytest.raises(CodingAgentError, match="no material change"):
        runtime.worker.apply_text_patch(
            "helper.py",
            (workspace / "helper.py").read_text(encoding="utf-8"),
        )


def test_executor_can_normalize_an_incomplete_planner_action(
    tmp_path: Path,
) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    planner = json.loads(provider.responses[0])
    planner["action"].pop("content")
    provider.responses[0] = json.dumps(planner)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    result = runtime.run_cycle("fix failing helper test", approval=True)

    assert result.status is CodingAgentPhase.COMPLETE
    assert "planner_proposal" in provider.prompts[1]


def test_executor_infers_modify_file_from_action_fields(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    executor = json.loads(provider.responses[1])
    executor["action"].pop("kind")
    provider.responses[1] = json.dumps(executor)
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
        allowed_commands=("git-status", "git-diff", "compileall", "pytest"),
    )

    result = runtime.run_cycle("fix failing helper test", approval=True)

    assert result.status is CodingAgentPhase.COMPLETE
    assert (workspace / "helper.py").read_text(encoding="utf-8").endswith(
        "return 42\n"
    )


def test_executor_rejects_response_without_actionable_fields(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    provider.responses[1] = json.dumps({"action": {}, "summary": "nothing"})
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
    )

    analysis = runtime.analyze("fix failing helper test")

    assert not analysis.valid
    assert "missing actionable kind" in analysis.reason
    assert "executor_response=" in runtime.status()["errors"][-1]


def test_prompts_forbid_noop_for_unresolved_work(tmp_path: Path) -> None:
    workspace = _demo_repo(tmp_path)
    provider = _provider()
    runtime = CodingAgentRuntime(
        workspace,
        state_dir=workspace / ".lco-state" / "coding-agent",
        provider=provider,
        model="gemma3:12b",
    )

    analysis = runtime.analyze("fix failing helper test")

    assert analysis.valid
    planner_prompt = json.loads(provider.prompts[0])
    executor_prompt = json.loads(provider.prompts[1])
    assert "required_output" in planner_prompt
    assert "required_output" in executor_prompt
    assert any(
        "Do not use noop" in instruction
        for instruction in planner_prompt["instructions"]
    )
    assert any(
        "Do not use noop" in instruction
        for instruction in executor_prompt["instructions"]
    )
