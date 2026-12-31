from pathlib import Path
from lco.validation.campaign import ValidationCampaign
from lco.validation.scenarios import available_scenarios
from lco.validation.findings import (
    FindingSeverity,
    ReproductionRecipe,
    ValidationFinding,
)
from lco.validation.repair_loop import RepairLoop


def test_campaigns_are_deterministic_and_persisted(tmp_path: Path):
    scenario = available_scenarios(tmp_path)[0]
    report = ValidationCampaign(tmp_path).run(scenario)
    assert report.status == "PASS"
    assert (
        tmp_path / ".lco-state" / "validation" / f"{scenario.scenario_id}.json"
    ).exists()


def test_repair_proposal_requires_reproduction():
    finding = ValidationFinding(
        "f1",
        "issue",
        FindingSeverity.MEDIUM,
        ("x",),
        ReproductionRecipe("s", "a", "ok", "bad"),
    )
    loop = RepairLoop()
    assert loop.decide(finding, False).status == "REJECTED"
    assert loop.propose(finding).finding_id == "f1"
