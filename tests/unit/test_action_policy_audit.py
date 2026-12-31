import json
from pathlib import Path

import pytest

from lco.ai.actions import ActionAuditLog, ActionExecutor, ActionState, create_safe_registry
from lco.ai.policy import ActionHistoryQuery, ActionPolicy, PersistentActionAuditStore, RiskLevel


def test_policy_levels_and_blocked_action() -> None:
    policy = ActionPolicy()
    assert policy.decide("open_data_folder").risk is RiskLevel.LOW
    assert policy.decide("create_folder").risk is RiskLevel.MEDIUM
    assert policy.decide("unknown").risk is RiskLevel.BLOCKED
    assert policy.decide("unknown").allowed is False


def test_persistent_audit_reopen_checksum_and_filter(tmp_path: Path) -> None:
    store = PersistentActionAuditStore(tmp_path / "audit.json")
    executor = ActionExecutor(create_safe_registry(tmp_path), ActionAuditLog(store))
    proposal = executor.registry.propose("show_status", {}, "status")
    approved = executor.approve(proposal)
    done, _ = executor.execute(approved)
    assert done.state is ActionState.EXECUTED
    reopened = PersistentActionAuditStore(tmp_path / "audit.json")
    records = reopened.records()
    assert len(records) == 2 and records[0].checksum
    assert ActionHistoryQuery(reopened).filter(state="EXECUTED")
    payload = json.loads((tmp_path / "audit.json").read_text())
    payload["schema"] = "bad"
    (tmp_path / "audit.json").write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        reopened.records()


def test_json_and_csv_export(tmp_path: Path) -> None:
    store = PersistentActionAuditStore(tmp_path / "audit.json")
    store.append("id", "show_status", "PROPOSED", "safe")
    assert store.export(tmp_path / "out.json").exists()
    assert store.export(tmp_path / "out.csv", fmt="csv").exists()
