"""Run against this checkout. Only the public benchmark performs external GETs."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from lco.benchmarks.real_world import BENCHMARK_SPECS, ReadonlyResearchAgent
from lco.selfrepair import ErrorCategory, ErrorEvent, ExperienceKB, ExperienceRecord, ExperienceStatus

SOURCES = {
    "job_search": ("https://www.python.org/jobs/", "https://weworkremotely.com/"),
    "used_market": ("https://www.apple.com/shop/refurbished", "https://www.backmarket.com/en-us"),
    "price_comparison": ("https://www.sparkfun.com/raspberry-pi-5-8gb.html", "https://www.adafruit.com/product/5813"),
    "stock_research": ("https://www.microsoft.com/en-us/Investor", "https://investor.apple.com/"),
    "multi_source": ("https://docs.python.org/3/", "https://www.python.org/downloads/"),
}
TOPICS = {
    "job_search": "job",
    "used_market": "refurbished",
    "price_comparison": "raspberry pi 5",
    "stock_research": "investor",
    "multi_source": "python",
}

REGRESSIONS = (
    "runtime_runner", "runtime_supervisor", "local_orchestration_flow",
    "productization_a32", "workflows_a33", "office_a34",
    "real_action_governance_a35", "autonomous_task_a36",
    "codex_supervisor_a37", "codex_supervisor_a38", "selfrepair_a39",
    "real_world_benchmarks_a39", "adaptive_agent_factory_a40",
)


def regressions(root: Path, evidence: Path):
    paths = [root / "tests" / "unit" / f"test_{name}.py" for name in REGRESSIONS]
    if not all(p.is_file() for p in paths):
        return {"status": "FAIL", "reason": "missing regression tests"}
    xml = evidence / "regression.xml"
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={xml}", *map(str, paths)],
        cwd=root, capture_output=True, timeout=300,
    )
    (evidence / "regression.log").write_bytes(proc.stdout + proc.stderr)
    cases = ET.parse(xml).findall(".//testcase") if xml.exists() else []
    counts = {p.stem: sum(c.get("classname", "").split(".")[-1] == p.stem for c in cases) for p in paths}
    ok = proc.returncode == 0 and all(counts.values()) and not any(
        c.find(tag) is not None for c in cases for tag in ("skipped", "failure", "error")
    )
    return {"status": "PASS" if ok else "FAIL", "cases": len(cases), "coverage": counts}


def memory(evidence: Path):
    path = evidence / "experience.json"
    kb = ExperienceKB(path)
    event = ErrorEvent.from_exception(ValueError("invalid row"), category=ErrorCategory.PARSER_FAILURE)
    item = kb.add(ExperienceRecord(error_signature=event.normalized_signature, title="Reject malformed row"))
    hidden = not ExperienceKB(path).retrieve(event)
    proof = evidence / "regression.xml"
    if not proof.is_file():
        return {"status": "FAIL", "reason": "missing current evidence"}
    kb.promote_verified(item.experience_id, evidence_paths=(str(proof),))
    reloaded = ExperienceKB(path)
    hits = reloaded.retrieve(event)
    verified = len(hits) == 1 and hits[0].experience_id == item.experience_id and hits[0].status == ExperienceStatus.VERIFIED
    reloaded.invalidate(item.experience_id, "input changed")
    invalidated = not ExperienceKB(path).retrieve(event)
    checks = dict(hidden=hidden, verified=verified, invalidated=invalidated)
    return {"status": "PASS" if all(checks.values()) else "FAIL", **checks}


def public_sources(evidence: Path):
    agent = ReadonlyResearchAgent(evidence / "public", timeout_seconds=12)
    checks = {}
    for spec in BENCHMARK_SPECS:
        key = spec.benchmark_id
        urls = SOURCES[key]
        result = agent.run(spec, query=spec.objective, sources=urls)
        saved = json.loads(Path(result.artifacts["json"]).read_bytes())
        with Path(result.artifacts["csv"]).open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream))
        markdown = Path(result.artifacts["md"]).read_text(encoding="utf-8")
        valid = (
            result.status == "PASS" and result.verification["read_only"]
            and len(result.items) == len(rows) == 2 and saved["items"] == result.items
            and {r["source_url"] for r in rows} == set(urls)
            and len({r["content_hash"] for r in rows}) == 2
            and all(url in markdown for url in urls)
            and all(
                all(item.get(field) for field in spec.required_fields)
                and item["content_hash"] == row["content_hash"] and item["content_hash"]
                and item["source_url"] == row["source_url"]
                and TOPICS[key] in (item["title"] + " " + item["excerpt"]).casefold()
                for item, row in zip(result.items, rows)
            )
        )
        checks[key] = {"status": "PASS" if valid else "FAIL", "sources": result.sources_succeeded}
    ok = set(checks) == set(SOURCES) and all(c["status"] == "PASS" for c in checks.values())
    return {"status": "PASS" if ok else "FAIL", "checks": checks}
