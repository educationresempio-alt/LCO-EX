from pathlib import Path

from lco.economy import ConsentDecision, EconomyLedger, EconomyRecord, MeasurementStatus


def test_economy_report_and_persistence(tmp_path: Path) -> None:
    ledger = EconomyLedger(tmp_path / "economy.json")
    ledger.add(EconomyRecord("t1", "qwen", True, 100, 0.0, 100.0, 0.9, 1, status=MeasurementStatus.MEASURED))
    ledger.add(EconomyRecord("t2", "cloud-sim", False, 200, 0.5, 200.0, 0.8, 1, "local insufficient"))
    report = ledger.report(estimated_cloud_cost=1.0)
    assert report.local_first_rate == 0.5
    assert report.estimated_cost_avoided == 0.5
    ledger.persist()
    assert len(EconomyLedger.load(tmp_path / "economy.json").report().records) == 2


def test_preview_consent_and_denial_audit() -> None:
    ledger = EconomyLedger()
    preview = ledger.preview("cloud-sim", "secret payload")
    assert preview.redacted and preview.payload == "[REDACTED]"
    audit = ledger.consent(ConsentDecision("r1", False, "cloud not justified"))
    assert audit.allowed is False
    assert audit.event == "consent_denied"
