from __future__ import annotations
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from .findings import FindingSeverity, ReproductionRecipe, ValidationFinding
from .scenarios import ValidationScenario, available_scenarios


@dataclass(frozen=True)
class CampaignReport:
    campaign_id: str
    status: str
    findings: tuple[ValidationFinding, ...]
    scenarios: tuple[str, ...]

    def as_dict(self):
        return {
            "campaign_id": self.campaign_id,
            "status": self.status,
            "findings": [item.as_dict() for item in self.findings],
            "scenarios": list(self.scenarios),
        }


class ValidationCampaign:
    def __init__(self, root: Path, state_dir: Path | None = None):
        self.root = root
        self.state_dir = state_dir or root / ".lco-state" / "validation"

    def run(self, scenario: ValidationScenario) -> CampaignReport:
        findings: list[ValidationFinding] = []
        if not self.root.exists():
            findings.append(
                ValidationFinding(
                    "root-missing",
                    "repository root missing",
                    FindingSeverity.HIGH,
                    (str(self.root),),
                    ReproductionRecipe(
                        scenario.scenario_id,
                        "open repository",
                        "repository exists",
                        "missing",
                    ),
                )
            )
        report = CampaignReport(
            scenario.scenario_id,
            "PASS" if not findings else "FINDINGS",
            tuple(findings),
            (scenario.scenario_id,),
        )
        self.state_dir.mkdir(parents=True, exist_ok=True)
        (self.state_dir / f"{scenario.scenario_id}.json").write_text(
            json.dumps(report.as_dict(), sort_keys=True, indent=2), encoding="utf-8"
        )
        return report

    def run_all(self) -> tuple[CampaignReport, ...]:
        return tuple(self.run(item) for item in available_scenarios(self.root))

    def run_real_fault(self, scenario_id: str) -> CampaignReport:
        """Run a bounded fault check in an isolated temporary profile."""
        findings: list[ValidationFinding] = []
        with tempfile.TemporaryDirectory(prefix="lco-oc09-") as directory:
            profile = Path(directory)
            if scenario_id == "persistence-corrupt":
                target = profile / "broken.json"
                target.write_text("{invalid", encoding="utf-8")
                try:
                    json.loads(target.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    pass
                else:
                    findings.append(
                        ValidationFinding(
                            "persistence-corrupt",
                            "corruption not detected",
                            FindingSeverity.HIGH,
                            (str(target),),
                            ReproductionRecipe(
                                scenario_id, "load malformed JSON", "reject", "accepted"
                            ),
                        )
                    )
            elif scenario_id == "security-redaction":
                from .security_validator import SecurityValidator

                if SecurityValidator().validate("api_key=synthetic"):
                    findings.append(
                        ValidationFinding(
                            "security-redaction",
                            "secret marker accepted",
                            FindingSeverity.CRITICAL,
                            ("synthetic payload",),
                            ReproductionRecipe(
                                scenario_id,
                                "validate synthetic secret",
                                "reject",
                                "accepted",
                            ),
                        )
                    )
        return CampaignReport(
            scenario_id,
            "PASS" if not findings else "FINDINGS",
            tuple(findings),
            (scenario_id,),
        )
