"""Dependency-light spreadsheet reader and reconciliation primitives.

CSV and XLSX are parsed with the standard library.  This keeps the Alpha
installation self-contained while supporting shared strings, formulas,
multiple sheets, merged-cell anchors and common Excel date formats.
"""
from __future__ import annotations

import csv
import datetime as dt
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


_NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_CELL_RE = re.compile(r"^([A-Za-z]+)(\d+)$")
_DATE_FORMATS = set(range(14, 23)) | {45, 46, 47}


def _column_number(reference: str) -> int:
    value = 0
    for char in reference:
        value = value * 26 + ord(char.upper()) - 64
    return value - 1


def _normalise_scalar(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, str):
        text = " ".join(value.replace("\u00a0", " ").split())
        if not text:
            return ""
        lowered = text.casefold()
        if lowered in {"true", "vero", "yes", "sì", "si"}:
            return True
        if lowered in {"false", "falso", "no"}:
            return False
        for parser in (lambda item: dt.datetime.fromisoformat(item), lambda item: dt.date.fromisoformat(item), lambda item: dt.time.fromisoformat(item)):
            try:
                return parser(text).isoformat()
            except ValueError:
                pass
        try:
            number = float(text.replace(".", "").replace(",", ".")) if "," in text else float(text)
            return int(number) if number.is_integer() else number
        except ValueError:
            return text
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


@dataclass(frozen=True)
class SpreadsheetSheet:
    name: str
    headers: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    values: tuple[tuple[Any, ...], ...]
    warnings: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        return {"name": self.name, "headers": list(self.headers), "rows": [dict(item) for item in self.rows], "values": [list(item) for item in self.values], "warnings": list(self.warnings)}


@dataclass(frozen=True)
class SpreadsheetDocument:
    path: str
    sheets: tuple[SpreadsheetSheet, ...]
    warnings: tuple[str, ...] = ()

    @property
    def rows(self) -> tuple[dict[str, Any], ...]:
        return self.sheets[0].rows if self.sheets else ()

    def as_dict(self) -> dict[str, object]:
        return {"path": self.path, "sheets": [sheet.as_dict() for sheet in self.sheets], "warnings": list(self.warnings)}

    def totals(self, *, sheet: str | None = None) -> dict[str, float]:
        selected = next((item for item in self.sheets if item.name == sheet), self.sheets[0] if self.sheets else None)
        totals: dict[str, float] = {}
        if selected is None:
            return totals
        for row in selected.rows:
            for key, value in row.items():
                if isinstance(value, bool):
                    continue
                if isinstance(value, (int, float)) and math.isfinite(float(value)):
                    totals[key] = totals.get(key, 0.0) + float(value)
        return {key: int(value) if value.is_integer() else round(value, 8) for key, value in totals.items()}


def _headers_and_rows(values: list[list[Any]]) -> tuple[tuple[str, ...], tuple[dict[str, Any], ...], list[str]]:
    warnings: list[str] = []
    nonempty = [row for row in values if any(str(item).strip() for item in row)]
    if not nonempty:
        return (), (), warnings
    header_index = next((index for index, row in enumerate(values) if any(str(item).strip() for item in row)), 0)
    raw_headers = values[header_index]
    headers: list[str] = []
    seen: dict[str, int] = {}
    for index, item in enumerate(raw_headers):
        name = str(item).strip() or f"column_{index + 1}"
        seen[name] = seen.get(name, 0) + 1
        headers.append(name if seen[name] == 1 else f"{name}_{seen[name]}")
    rows: list[dict[str, Any]] = []
    for row_index, raw in enumerate(values[header_index + 1 :], start=header_index + 2):
        padded = list(raw) + [""] * max(0, len(headers) - len(raw))
        record = {headers[index]: _normalise_scalar(padded[index]) for index in range(len(headers))}
        if any(value != "" for value in record.values()):
            record["_row"] = row_index
            rows.append(record)
    if header_index > 0:
        warnings.append(f"header rilevato alla riga {header_index + 1}")
    return tuple(headers), tuple(rows), warnings


def _read_csv(path: Path) -> SpreadsheetDocument:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    values = [list(row) for row in csv.reader(text.splitlines(), dialect)]
    headers, rows, warnings = _headers_and_rows(values)
    return SpreadsheetDocument(str(path), (SpreadsheetSheet(path.stem, headers, rows, tuple(tuple(row) for row in values), tuple(warnings)),), tuple(warnings))


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    except (KeyError, ET.ParseError):
        return []
    values: list[str] = []
    for item in root.findall("main:si", _NS):
        parts = [node.text or "" for node in item.findall(".//main:t", _NS)]
        values.append("".join(parts))
    return values


def _styles(archive: zipfile.ZipFile) -> set[int]:
    try:
        root = ET.fromstring(archive.read("xl/styles.xml"))
    except (KeyError, ET.ParseError):
        return set()
    custom: dict[int, str] = {}
    numfmts = root.find("main:numFmts", _NS)
    if numfmts is not None:
        for item in numfmts.findall("main:numFmt", _NS):
            custom[int(item.attrib.get("numFmtId", "0"))] = item.attrib.get("formatCode", "")
    dates = {item for item, code in custom.items() if any(token in code.casefold() for token in ("yy", "dd", "mm", "hh", "ss"))}
    cellxfs = root.find("main:cellXfs", _NS)
    if cellxfs is None:
        return dates
    for index, item in enumerate(cellxfs.findall("main:xf", _NS)):
        if int(item.attrib.get("numFmtId", "0")) in _DATE_FORMATS or int(item.attrib.get("numFmtId", "0")) in dates:
            dates.add(index)
    return dates


def _excel_value(raw: str, cell_type: str, shared: list[str], style: int, date_styles: set[int]) -> Any:
    if cell_type == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            return ""
    if cell_type in {"inlineStr", "str"}:
        return raw
    if cell_type == "b":
        return raw == "1"
    if raw == "":
        return ""
    try:
        number = float(raw)
        if style in date_styles:
            base = dt.datetime(1899, 12, 30)
            value = base + dt.timedelta(days=number)
            return value.isoformat(sep=" ") if value.time() else value.date().isoformat()
        return int(number) if number.is_integer() else number
    except (ValueError, OverflowError):
        return raw


def _read_xlsx(path: Path) -> SpreadsheetDocument:
    warnings: list[str] = []
    with zipfile.ZipFile(path) as archive:
        shared = _shared_strings(archive)
        date_styles = _styles(archive)
        try:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            relations = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        except (KeyError, ET.ParseError) as exc:
            raise ValueError(f"invalid XLSX workbook: {path}") from exc
        rel_map = {item.attrib.get("Id", ""): item.attrib.get("Target", "") for item in relations.findall("pkg:Relationship", _NS)}
        sheets: list[SpreadsheetSheet] = []
        for index, sheet in enumerate(workbook.findall("main:sheets/main:sheet", _NS), start=1):
            name = sheet.attrib.get("name", f"Sheet{index}")
            target = rel_map.get(sheet.attrib.get("{%s}id" % _NS["rel"], ""), f"worksheets/sheet{index}.xml")
            member = target.lstrip("/")
            if not member.startswith("xl/"):
                member = "xl/" + member
            try:
                root = ET.fromstring(archive.read(member))
            except (KeyError, ET.ParseError):
                warnings.append(f"foglio non leggibile: {name}")
                continue
            values: dict[int, dict[int, Any]] = {}
            max_column = 0
            for xml_row in root.findall("main:sheetData/main:row", _NS):
                row_number = int(xml_row.attrib.get("r", str(len(values) + 1))) - 1
                for cell in xml_row.findall("main:c", _NS):
                    ref = cell.attrib.get("r", "")
                    match = _CELL_RE.match(ref)
                    if match is None:
                        continue
                    column = _column_number(match.group(1))
                    max_column = max(max_column, column)
                    value_node = cell.find("main:v", _NS)
                    inline = cell.find("main:is", _NS)
                    raw = "" if value_node is None else value_node.text or ""
                    if inline is not None:
                        raw = "".join(node.text or "" for node in inline.findall(".//main:t", _NS))
                    formula = cell.find("main:f", _NS)
                    value: Any = _excel_value(raw, cell.attrib.get("t", ""), shared, int(cell.attrib.get("s", "0")), date_styles)
                    if formula is not None and formula.text:
                        value = {"formula": f"={formula.text}", "value": value}
                    values.setdefault(row_number, {})[column] = value
            matrix: list[list[Any]] = []
            for row_number in range(max(values.keys(), default=-1) + 1):
                row_values = values.get(row_number, {})
                matrix.append([row_values.get(column, "") for column in range(max_column + 1)])
            headers, records, sheet_warnings = _headers_and_rows(matrix)
            merges = root.find("main:mergeCells", _NS)
            if merges is not None and list(merges):
                sheet_warnings.append("celle unite rilevate; usato il valore della cella principale")
            sheets.append(SpreadsheetSheet(name, headers, records, tuple(tuple(row) for row in matrix), tuple(sheet_warnings)))
        return SpreadsheetDocument(str(path), tuple(sheets), tuple(warnings))


def read_spreadsheet(path: str | Path) -> SpreadsheetDocument:
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.suffix.casefold() == ".csv":
        return _read_csv(source)
    if source.suffix.casefold() == ".xlsx":
        return _read_xlsx(source)
    raise ValueError(f"formato spreadsheet non supportato: {source.suffix}")


def compare_spreadsheets(left: SpreadsheetDocument, right: SpreadsheetDocument, *, key: str | None = None) -> dict[str, Any]:
    left_rows, right_rows = list(left.rows), list(right.rows)
    key_name = key if key and all(key in row for row in left_rows + right_rows) else None
    left_map = {str(row.get(key_name)): row for row in left_rows} if key_name else {str(index): row for index, row in enumerate(left_rows)}
    right_map = {str(row.get(key_name)): row for row in right_rows} if key_name else {str(index): row for index, row in enumerate(right_rows)}
    differences: list[dict[str, Any]] = []
    for row_key in sorted(set(left_map) | set(right_map)):
        if row_key not in left_map:
            differences.append({"key": row_key, "kind": "missing_left", "right": right_map[row_key]})
        elif row_key not in right_map:
            differences.append({"key": row_key, "kind": "missing_right", "left": left_map[row_key]})
        elif left_map[row_key] != right_map[row_key]:
            differences.append({"key": row_key, "kind": "mismatch", "left": left_map[row_key], "right": right_map[row_key]})
    return {
        "equal": not differences,
        "key": key_name or "row_index",
        "left_rows": len(left_rows),
        "right_rows": len(right_rows),
        "differences": differences,
        "left_totals": left.totals(),
        "right_totals": right.totals(),
        "warnings": list(left.warnings + right.warnings),
        "source_references": {"left": left.path, "right": right.path},
    }


__all__ = ["SpreadsheetDocument", "SpreadsheetSheet", "compare_spreadsheets", "read_spreadsheet"]
