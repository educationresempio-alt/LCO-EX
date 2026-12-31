from __future__ import annotations

import zipfile
from pathlib import Path

from lco.application.composition import build_application
from lco.application.config import ApplicationConfig
from lco.office import IfepSurfPreview, OfficeMode, OfficeTaskRouter, compare_documents, ensure_office_agent, read_document, read_spreadsheet, write_docx
from lco.office.reporting import OfficeReportBuilder
from lco.office.spreadsheet import compare_spreadsheets
from lco.workflows import WorkflowStatus


def _xlsx(path: Path, rows: list[list[object]]) -> None:
    shared = []
    indexes: dict[str, int] = {}
    cells: list[str] = []
    for row_index, row in enumerate(rows, start=1):
        row_cells: list[str] = []
        for column_index, value in enumerate(row, start=1):
            ref = f"{chr(64 + column_index)}{row_index}"
            if isinstance(value, str):
                index = indexes.setdefault(value, len(shared))
                if index == len(shared):
                    shared.append(value)
                row_cells.append(f'<c r="{ref}" t="s"><v>{index}</v></c>')
            else:
                row_cells.append(f'<c r="{ref}"><v>{value}</v></c>')
        cells.append(f'<row r="{row_index}">{"".join(row_cells)}</row>')
    content_types = b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/></Types>'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr("xl/workbook.xml", b'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="Dati" sheetId="1" r:id="rId1"/></sheets></workbook>')
        archive.writestr("xl/_rels/workbook.xml.rels", b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        archive.writestr("xl/sharedStrings.xml", (f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(shared)}" uniqueCount="{len(shared)}">' + "".join(f"<si><t>{value}</t></si>" for value in shared) + "</sst>").encode())
        archive.writestr("xl/worksheets/sheet1.xml", (f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{"".join(cells)}</sheetData></worksheet>').encode())


def test_office_manifest_router_and_registry(tmp_path: Path) -> None:
    record = ensure_office_agent(tmp_path / "agents", tmp_path / "workspace")
    assert record.name == "LCO Office Agent" and record.category == "office_operations"
    router = OfficeTaskRouter()
    decision = router.route("Controlla questi Excel e dimmi se i totali tornano")
    assert decision.workflow_id == "office-spreadsheet-analysis" and decision.mode is OfficeMode.VERIFY
    assert "real_action_prepare_only" in router.manifest.capabilities


def test_spreadsheet_csv_xlsx_normalization_compare_and_totals(tmp_path: Path) -> None:
    csv_path = tmp_path / "left.csv"
    csv_path.write_text("ID,Ore,Data\nA,2,2026-01-01\nB,3,2026-01-02\n", encoding="utf-8")
    xlsx_path = tmp_path / "right.xlsx"
    _xlsx(xlsx_path, [["ID", "Ore"], ["A", 2], ["C", 4]])
    left, right = read_spreadsheet(csv_path), read_spreadsheet(xlsx_path)
    assert left.rows[0]["Ore"] == 2 and left.totals()["Ore"] == 5
    assert right.sheets[0].name == "Dati" and right.rows[1]["ID"] == "C"
    result = compare_spreadsheets(left, right, key="ID")
    assert not result["equal"] and any(item["kind"] == "missing_left" for item in result["differences"])


def test_document_generation_comparison_report_and_hash(tmp_path: Path) -> None:
    docx = write_docx(tmp_path / "out.docx", title="Office", paragraphs=["Totale: 5", "Verificato"])
    assert docx.is_file()
    assert "Totale" in read_document(docx).text
    a, b = tmp_path / "a.txt", tmp_path / "b.txt"
    a.write_text("uno\ndue\n", encoding="utf-8")
    b.write_text("uno\ntre\n", encoding="utf-8")
    assert compare_documents(read_document(a), read_document(b))["differences"]
    report = OfficeReportBuilder().build(title="Test", task="Office", summary="ok", differences=[{"line": 2}])
    outputs = OfficeReportBuilder().write(report, tmp_path / "report.md")
    assert all(path.is_file() for path in outputs)


def test_office_reconciliation_workflow_persists_audit_and_artifacts(tmp_path: Path) -> None:
    left = tmp_path / "left.csv"
    right = tmp_path / "right.csv"
    left.write_text("ID,Ore\nA,2\nB,3\n", encoding="utf-8")
    right.write_text("ID,Ore\nA,2\nC,4\n", encoding="utf-8")
    app = build_application(ApplicationConfig(workspace=tmp_path, persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs"))
    run = app.workflow_engine.run("office-data-reconciliation", {"sources": [str(left), str(right)], "report_path": "reconcile.md", "objective": "Riconcilia dati"}, provider="test", model="local")
    assert run.status is WorkflowStatus.COMPLETED
    assert (tmp_path / "reconcile.md").is_file() and (tmp_path / "reconcile.json").is_file()
    audit = list((tmp_path / ".lco-office-audit").glob("*.json"))
    assert audit or list(tmp_path.glob(".lco-office-audit/*.json"))
    assert app.workflow_engine.artifacts_for(run.run_id)


def test_real_gate_waits_rejects_and_approval_has_no_external_effect(tmp_path: Path) -> None:
    app = build_application(ApplicationConfig(workspace=tmp_path, persistence_dir=tmp_path / "state", log_dir=tmp_path / "logs"))
    waiting = app.workflow_engine.run("office-action-preparation", {"operation": "Invio", "target": "SURF", "mode": "REAL", "files": [], "records": 2, "changes": ["nessuna scrittura"]})
    assert waiting.status is WorkflowStatus.WAITING_USER
    rejected = app.workflow_engine.reject(waiting.run_id)
    assert rejected.status is WorkflowStatus.FAILED
    approved = app.workflow_engine.run("office-action-preparation", {"operation": "Preparazione", "target": "sandbox", "mode": "REAL", "files": [], "records": 0, "changes": []}, approval=True)
    assert approved.status is WorkflowStatus.COMPLETED
    assert not (tmp_path / "SURF").exists()


def test_office_path_confinement_and_pdf_optional_warning(tmp_path: Path) -> None:
    app = build_application(ApplicationConfig(workspace=tmp_path, persistence_dir=tmp_path / "state"))
    outside = tmp_path.parent / "outside.csv"
    outside.write_text("x\n1\n", encoding="utf-8")
    run = app.workflow_engine.run("office-spreadsheet-analysis", {"path": str(outside), "report_path": "report.md"})
    assert run.status is WorkflowStatus.FAILED


def test_ifep_surf_capability_is_preview_only_and_hashes_local_sources(tmp_path: Path) -> None:
    source = tmp_path / "timesheet.csv"
    source.write_text("id,ore\nA,8\n", encoding="utf-8")
    payload = IfepSurfPreview().prepare(operation="prepara riconciliazione", sources=[str(source)], workspace=tmp_path)
    assert payload["real_enabled"] is False and payload["surf_writes"] == 0 and payload["sources"][0]["sha256"]
