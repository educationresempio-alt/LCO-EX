from __future__ import annotations

import runpy
from pathlib import Path
from typing import Any, Callable, cast


SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "golden_a41.py"


def _harness() -> dict[str, Any]:
    return runpy.run_path(str(SCRIPT), run_name="lco_golden_a41_test")


def test_a41_coding_harness_applies_and_verifies_real_edit(tmp_path: Path) -> None:
    run = cast(Callable[[Path], dict[str, Any]], _harness()["run_coding_workflow"])

    result = run(tmp_path)

    assert result["status"] == "PASS"
    assert result["workflow_status"] == "COMPLETED"
    assert result["edit_strategy"] == "STRUCTURED_EDIT"
    assert result["before_sha256"] != result["after_sha256"]
    assert result["test_exit_code"] == 0
    assert result["workspace_confined"] is True


def test_a41_failure_matrix_is_local_bounded_and_cleans_children(
    tmp_path: Path,
) -> None:
    run = cast(Callable[[Path], dict[str, Any]], _harness()["run_failure_injection"])

    result = run(tmp_path)

    assert result["status"] == "PASS"
    assert result["network_configuration_changes"] == 0
    assert result["remote_access_changes"] == 0
    assert result["surf_writes"] == 0
    assert result["cases"]["tool_timeout_and_cleanup"]["status"] == "PASS"
    assert result["cases"]["browser_disconnect_restart"]["status"] == "PASS"
    assert all(item["status"] == "PASS" for item in result["cases"].values())


def test_missing_current_evidence_fails(tmp_path: Path) -> None:
    checks = runpy.run_path(str(SCRIPT.with_name("current_checks.py")))
    assert checks["regressions"](tmp_path, tmp_path)["status"] == "FAIL"
    assert checks["memory"](tmp_path)["status"] == "FAIL"
    assert _harness()["verify_audit_artifacts"](tmp_path)["status"] == "FAIL"
