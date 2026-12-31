"""LCO Office Agent vertical operations."""
from .models import ActionPreview, OfficeAgentManifest, OfficeMode, OfficeRouteDecision, OfficeTaskType
from .agent import ensure_office_agent
from .documents import OfficeDocument, compare_documents, document_text, file_hash, read_document, write_docx
from .ifep import IfepSurfPreview
from .reporting import OfficeReportBuilder
from .router import OfficeTaskRouter
from .service import OfficeOperations
from .spreadsheet import SpreadsheetDocument, SpreadsheetSheet, compare_spreadsheets, read_spreadsheet

__all__ = ["ActionPreview", "IfepSurfPreview", "OfficeAgentManifest", "OfficeMode", "OfficeRouteDecision", "OfficeTaskRouter", "OfficeOperations", "OfficeReportBuilder", "OfficeTaskType", "OfficeDocument", "SpreadsheetDocument", "SpreadsheetSheet", "compare_documents", "compare_spreadsheets", "document_text", "ensure_office_agent", "file_hash", "read_document", "read_spreadsheet", "write_docx"]
