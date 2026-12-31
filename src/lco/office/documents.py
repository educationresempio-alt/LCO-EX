"""Document readers and dependency-light DOCX generation."""
from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree as ET

from .spreadsheet import SpreadsheetDocument, read_spreadsheet


@dataclass(frozen=True)
class OfficeDocument:
    path: str
    kind: str
    text: str = ""
    data: dict[str, Any] | None = None
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"path": self.path, "kind": self.kind, "text": self.text, "warnings": list(self.warnings)}
        if self.data is not None:
            payload["data"] = self.data
        return payload


def _read_docx(path: Path) -> OfficeDocument:
    try:
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError(f"DOCX non valido: {path}") from exc
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError(f"DOCX XML non valido: {path}") from exc
    text = "\n".join((node.text or "") for node in root.iter() if node.tag.endswith("}t"))
    return OfficeDocument(str(path), "docx", text)


def _read_pdf(path: Path) -> OfficeDocument:
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]
    except ImportError:
        return OfficeDocument(str(path), "pdf", warnings=("pypdf non installato: PDF mantenuto in sola lettura non estratto",))
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return OfficeDocument(str(path), "pdf", text)


def read_document(path: str | Path) -> OfficeDocument:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    suffix = source.suffix.casefold()
    if suffix in {".xlsx", ".csv"}:
        spreadsheet: SpreadsheetDocument = read_spreadsheet(source)
        return OfficeDocument(str(source), "spreadsheet", data=spreadsheet.as_dict(), warnings=spreadsheet.warnings)
    if suffix == ".docx":
        return _read_docx(source)
    if suffix == ".pdf":
        return _read_pdf(source)
    if suffix in {".txt", ".md", ".json", ".xml", ".html"}:
        return OfficeDocument(str(source), suffix[1:], source.read_text(encoding="utf-8-sig", errors="replace"))
    raise ValueError(f"formato documento non supportato: {suffix}")


def document_text(document: OfficeDocument) -> str:
    if document.text:
        return document.text
    if document.data:
        return json.dumps(document.data, ensure_ascii=False, indent=2, default=str)
    return ""


def _docx_package(title: str, paragraphs: Iterable[str]) -> dict[str, bytes]:
    body = [f'<w:p><w:r><w:t xml:space="preserve">{escape(title)}</w:t></w:r></w:p>']
    for paragraph in paragraphs:
        body.append(f'<w:p><w:r><w:t xml:space="preserve">{escape(str(paragraph))}</w:t></w:r></w:p>')
    body_xml = "".join(body)
    document = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body_xml}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>'''.encode("utf-8")
    return {
        "[Content_Types].xml": b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>''',
        "_rels/.rels": b'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>''',
        "word/document.xml": document,
    }


def write_docx(path: str | Path, *, title: str, paragraphs: Iterable[str]) -> Path:
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        from docx import Document  # type: ignore[import-not-found]
    except ImportError:
        package = _docx_package(title, paragraphs)
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in package.items():
                archive.writestr(name, content)
    else:
        document = Document()
        document.add_heading(title, level=1)
        for paragraph in paragraphs:
            document.add_paragraph(str(paragraph))
        document.save(str(target))
    return target


def file_hash(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compare_documents(left: OfficeDocument, right: OfficeDocument) -> dict[str, Any]:
    left_text, right_text = document_text(left), document_text(right)
    left_lines, right_lines = left_text.splitlines(), right_text.splitlines()
    max_len = max(len(left_lines), len(right_lines))
    differences = [{"line": index + 1, "left": left_lines[index] if index < len(left_lines) else None, "right": right_lines[index] if index < len(right_lines) else None} for index in range(max_len) if (left_lines[index] if index < len(left_lines) else None) != (right_lines[index] if index < len(right_lines) else None)]
    return {"equal": not differences, "differences": differences, "left": left.path, "right": right.path, "left_kind": left.kind, "right_kind": right.kind, "warnings": list(left.warnings + right.warnings)}


__all__ = ["OfficeDocument", "compare_documents", "document_text", "file_hash", "read_document", "write_docx"]
