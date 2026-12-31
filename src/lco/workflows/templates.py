"""Safe, explicit workflow templates available to user task intake."""
from __future__ import annotations

from .models import HumanGate, RetryPolicy, WorkflowDefinition, WorkflowStep


def workflow_templates() -> tuple[WorkflowDefinition, ...]:
    base = (
        WorkflowDefinition(
            "document-data-report", "Analizza file e genera report", "Lettura, analisi e report verificato", "1.0.0", "general-automation-demo",
            input_schema={"path": "file", "report_path": "file"},
            steps=(
                WorkflowStep("read", "Leggi il file", "read_text", tool="filesystem"),
                WorkflowStep("report", "Scrivi il report", "generate_markdown", tool="filesystem", depends_on=("read",), input={"path": "${report_path}", "title": "Report LCO", "body": "${read.text}"}),
            ), tool_requirements=("filesystem",), artifact_outputs=("md",), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "compare-datasets", "Confronta due dataset/file", "Confronto locale e report delle differenze", "1.0.0", "general-automation-demo",
            input_schema={"left": "file", "right": "file", "report_path": "file"},
            steps=(
                WorkflowStep("compare", "Confronta i file", "compare_text", tool="filesystem"),
                WorkflowStep("report", "Genera il confronto", "generate_json", tool="filesystem", depends_on=("compare",), input={"path": "${report_path}", "payload": "${compare}"}),
            ), tool_requirements=("filesystem",), artifact_outputs=("json",), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "code-edit-test", "Modifica progetto di codice e testa", "Workflow governato per modifica e verifica", "1.0.0", "developer-demo",
            input_schema={
                "workspace": "directory",
                "objective": "string",
                "file_path": "optional file",
                "old_string": "optional exact string",
                "new_string": "optional exact string",
                "test_paths": "optional files",
            },
            steps=(WorkflowStep("code", "Modifica il progetto", "structured_edit", tool="coding", gate=HumanGate.CONFIRM_REQUIRED), WorkflowStep("test", "Esegui i test", "test", tool="coding", depends_on=("code",))),
            tool_requirements=("coding", "filesystem"), human_gates=(HumanGate.CONFIRM_REQUIRED,), artifact_outputs=("log",), resumable=True,
        ),
        WorkflowDefinition(
            "browser-readonly", "Ricerca browser read-only", "Navigazione, estrazione e report senza invii", "1.0.0", "general-automation-demo",
            input_schema={"url": "url", "report_path": "file"},
            steps=(WorkflowStep("browse", "Leggi la pagina", "browser_readonly", tool="browser_cdp"), WorkflowStep("report", "Salva il risultato", "generate_markdown", tool="filesystem", depends_on=("browse",), input={"path": "${report_path}", "title": "Risultato browser", "body": "${browse.text}"})),
            tool_requirements=("browser_cdp", "filesystem"), artifact_outputs=("md",), resumable=True,
        ),
        WorkflowDefinition(
            "local-automation", "Automazione locale", "Filesystem sandbox e PowerShell governato", "1.0.0", "general-automation-demo",
            input_schema={"script": "file", "report_path": "file"},
            steps=(WorkflowStep("command", "Esegui comando controllato", "powershell", tool="powershell"), WorkflowStep("report", "Salva output", "generate_markdown", tool="filesystem", depends_on=("command",), input={"path": "${report_path}", "title": "Automazione locale", "body": "${command.stdout}"})),
            tool_requirements=("powershell", "filesystem"), artifact_outputs=("txt", "md"), resumable=True,
        ),
        WorkflowDefinition(
            "custom-workflow", "Workflow personalizzato", "Sequenza configurabile di step governati", "1.0.0", "developer-demo",
            input_schema={"objective": "string"}, steps=(WorkflowStep("prepare", "Prepara il lavoro", "noop", tool="filesystem"),), tool_requirements=("filesystem",), resumable=True,
        ),
    )
    office = (
        WorkflowDefinition(
            "office-spreadsheet-analysis", "Controlla Excel/CSV", "Lettura fogli, header, normalizzazione, totali e report", "1.0.0", "lco-office-agent",
            input_schema={"path": "file", "report_path": "file"},
            steps=(
                WorkflowStep("read", "Leggi spreadsheet", "spreadsheet_read", tool="spreadsheet_engine"),
                WorkflowStep("report", "Genera report Office", "office_report", tool="report_builder", depends_on=("read",), input={"path": "${report_path}", "payload": "${read}"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("spreadsheet_engine", "report_builder", "filesystem"), artifact_outputs=("md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-data-reconciliation", "Riconcilia dati Office", "Confronto di due o più fonti con mismatch e totali", "1.0.0", "lco-office-agent",
            input_schema={"sources": "files", "report_path": "file"},
            steps=(
                WorkflowStep("reconcile", "Riconcilia fonti", "office_reconcile", tool="spreadsheet_engine"),
                WorkflowStep("report", "Genera report riconciliazione", "office_report", tool="report_builder", depends_on=("reconcile",), input={"path": "${report_path}", "payload": "${reconcile}", "title": "Riconciliazione Office"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("spreadsheet_engine", "report_builder", "filesystem"), artifact_outputs=("md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-document-generation", "Genera documento Office", "Generazione DOCX in workspace da dati strutturati", "1.0.0", "lco-office-agent",
            input_schema={"data": "object", "path": "file", "title": "string"},
            steps=(
                WorkflowStep("document", "Genera DOCX", "document_generate", tool="document_generator"),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("document",)),
            ), tool_requirements=("document_generator", "filesystem"), artifact_outputs=("docx", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-document-comparison", "Confronta documenti Office", "Confronto read-only di TXT, CSV, XLSX, DOCX e PDF disponibili", "1.0.0", "lco-office-agent",
            input_schema={"left": "file", "right": "file", "report_path": "file"},
            steps=(
                WorkflowStep("compare", "Confronta documenti", "document_compare", tool="document_reader"),
                WorkflowStep("report", "Genera report differenze", "office_report", tool="report_builder", depends_on=("compare",), input={"path": "${report_path}", "payload": "${compare}", "title": "Confronto documenti"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("document_reader", "report_builder", "filesystem"), artifact_outputs=("md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-report-builder", "Genera report Office", "Report standard con fonti, controlli, anomalie e conclusione", "1.0.0", "lco-office-agent",
            input_schema={"payload": "object", "report_path": "file", "objective": "string"},
            steps=(
                WorkflowStep("report", "Costruisci report", "office_report", tool="report_builder", input={"path": "${report_path}", "payload": "${payload}", "task": "${objective}"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("report_builder", "filesystem"), artifact_outputs=("md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-browser-readonly", "Controllo browser Office read-only", "Lettura pagina, estrazione testo e report senza invii", "1.0.0", "lco-office-agent",
            input_schema={"url": "url", "report_path": "file", "local_path": "file"},
            steps=(
                WorkflowStep("browse", "Leggi pagina", "browser_readonly", tool="browser_cdp"),
                WorkflowStep("compare", "Confronta con fonte locale", "office_browser_compare", tool="document_reader", depends_on=("browse",), input={"page_text": "${browse.text}", "local_path": "${local_path}"}),
                WorkflowStep("report", "Salva estrazione", "office_report", tool="report_builder", depends_on=("compare",), input={"path": "${report_path}", "payload": "${compare}", "title": "Browser Office read-only"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("browser_cdp", "report_builder", "filesystem"), artifact_outputs=("png", "md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-local-automation", "Automazione locale Office", "Elaborazione sandbox e PowerShell allowlistato", "1.0.0", "lco-office-agent",
            input_schema={"script": "file", "report_path": "file"},
            steps=(
                WorkflowStep("command", "Esegui comando controllato", "powershell", tool="powershell"),
                WorkflowStep("report", "Salva output", "office_report", tool="report_builder", depends_on=("command",), input={"path": "${report_path}", "payload": "${command}", "title": "Automazione Office locale"}),
                WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("report",)),
            ), tool_requirements=("powershell", "report_builder", "filesystem"), artifact_outputs=("txt", "md", "json"), retry_policy=RetryPolicy(2), resumable=True,
        ),
        WorkflowDefinition(
            "office-action-preparation", "Prepara azione operativa", "Preview di azioni persistenti senza esecuzione REAL", "1.0.0", "lco-office-agent",
            input_schema={"operation": "string", "target": "string", "files": "files", "records": "integer", "changes": "list"},
            steps=(
                WorkflowStep("preview", "Mostra action preview", "office_action_prepare", tool="action_preview", gate=HumanGate.REAL_ACTION),
                WorkflowStep("audit", "Registra decisione", "office_audit", tool="filesystem", depends_on=("preview",)),
            ), tool_requirements=("action_preview", "filesystem"), human_gates=(HumanGate.REAL_ACTION,), artifact_outputs=("json",), retry_policy=RetryPolicy(1), resumable=True,
        ),
        WorkflowDefinition(
            "office-custom-workflow", "Workflow Office personalizzato", "Template governato per lavoro documentale misto", "1.0.0", "lco-office-agent",
            input_schema={"objective": "string"}, steps=(WorkflowStep("prepare", "Prepara il lavoro", "noop", tool="filesystem"), WorkflowStep("audit", "Registra audit", "office_audit", tool="filesystem", depends_on=("prepare",))), tool_requirements=("filesystem",), resumable=True,
        ),
    )
    return base + office


__all__ = ["workflow_templates"]
