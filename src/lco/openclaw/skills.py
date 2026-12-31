"""AgentSkills parser and deny-by-default quarantine importer."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from uuid import uuid5, NAMESPACE_URL

from .models import ImportResult, ImportedSkill, PermissionManifest, SkillImportState, SkillMetadata, SkillRisk
from .scanner import SkillSecurityScanner


class SkillParseError(ValueError):
    """Raised when a skill cannot be safely parsed."""


def _list_value(value: str) -> tuple[str, ...]:
    value = value.strip()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return tuple(item.strip().strip("'\"") for item in value.split(",") if item.strip())


class AgentSkillParser:
    """Parse SKILL.md frontmatter and prose without evaluating YAML or code."""

    def __init__(self, *, max_bytes: int = 1_000_000) -> None:
        self.max_bytes = max_bytes

    def parse(self, skill_dir: Path) -> SkillMetadata:
        root = skill_dir.expanduser().resolve()
        if not root.is_dir():
            raise SkillParseError("skill directory does not exist")
        document = root / "SKILL.md"
        if not document.is_file() or document.is_symlink():
            raise SkillParseError("SKILL.md is required and must be a regular file")
        if document.stat().st_size > self.max_bytes:
            raise SkillParseError("SKILL.md exceeds parser limit")
        text = document.read_text(encoding="utf-8-sig", errors="strict")
        frontmatter, body = self._frontmatter(text)
        heading = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        name = str(frontmatter.get("name") or (heading.group(1).strip() if heading else root.name)).strip()
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", name):
            raise SkillParseError("invalid skill name")
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise SkillParseError("symlinks are not accepted")
            if path.is_file():
                relative = path.relative_to(root).as_posix().encode("utf-8")
                digest.update(relative)
                digest.update(path.read_bytes())
        return SkillMetadata(
            name=name,
            description=str(frontmatter.get("description", "")).strip(),
            version=str(frontmatter.get("version", "unknown")),
            author=str(frontmatter.get("author", "unknown")),
            license=str(frontmatter.get("license", frontmatter.get("licence", "UNKNOWN_LICENSE"))).strip() or "UNKNOWN_LICENSE",
            required_tools=_list_value(str(frontmatter.get("tools", frontmatter.get("required_tools", "")))),
            prerequisites=_list_value(str(frontmatter.get("prerequisites", ""))),
            environment_variables=_list_value(str(frontmatter.get("env", frontmatter.get("environment_variables", "")))),
            instructions=body.strip(),
            examples=tuple(line.strip() for line in body.splitlines() if line.strip().startswith("Example:")),
            declared_risks=_list_value(str(frontmatter.get("risks", ""))),
            dependencies=_list_value(str(frontmatter.get("dependencies", ""))),
            entry_point=str(frontmatter.get("entry_point", "")),
            source_path=str(root),
            source_hash=digest.hexdigest(),
        )

    @staticmethod
    def _frontmatter(text: str) -> tuple[dict[str, str], str]:
        lines = text.splitlines()
        if not lines or lines[0].strip() != "---":
            return {}, text
        try:
            end = next(index for index, line in enumerate(lines[1:], 1) if line.strip() == "---")
        except StopIteration as exc:
            raise SkillParseError("unterminated YAML frontmatter") from exc
        values: dict[str, str] = {}
        for line in lines[1:end]:
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            if ":" not in line:
                raise SkillParseError("invalid frontmatter line")
            key, value = line.split(":", 1)
            key = key.strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", key):
                raise SkillParseError("invalid frontmatter key")
            values[key] = value.strip().strip("'\"")
        return values, "\n".join(lines[end + 1 :])


class OpenClawSkillImporter:
    """Copy skills into quarantine; importing never enables or executes them."""

    def __init__(self, quarantine_root: Path, *, parser: AgentSkillParser | None = None, scanner: SkillSecurityScanner | None = None) -> None:
        self.quarantine_root = quarantine_root.expanduser().resolve()
        self.parser = parser or AgentSkillParser()
        self.scanner = scanner or SkillSecurityScanner()
        self.quarantine_root.mkdir(parents=True, exist_ok=True)

    def discover(self, root: Path) -> tuple[SkillMetadata, ...]:
        root = root.expanduser().resolve()
        if not root.is_dir():
            return ()
        found: list[SkillMetadata] = []
        candidates = [root] if (root / "SKILL.md").exists() else [path.parent for path in root.rglob("SKILL.md") if path.is_file()]
        for candidate in sorted(set(candidates)):
            try:
                found.append(self.parser.parse(candidate))
            except (OSError, SkillParseError):
                continue
        return tuple(found)

    def import_skill(self, source: Path, *, source_url: str = "", repository: str = "", commit: str = "") -> ImportResult:
        source = source.expanduser().resolve()
        metadata = self.parser.parse(source)
        scan = self.scanner.scan(source)
        skill_id = str(uuid5(NAMESPACE_URL, metadata.name + ":" + metadata.source_hash))
        destination = self.quarantine_root / skill_id
        if destination.exists():
            shutil.rmtree(destination)
        self._copy_safe(source, destination)
        permissions = PermissionManifest(
            filesystem_read=True,
            filesystem_write=False,
            network_read=False,
            user_confirmation=True,
            risk_level=scan.risk,
        ).validate()
        state = (
            SkillImportState.QUARANTINED
            if metadata.license == "UNKNOWN_LICENSE"
            or scan.risk in {SkillRisk.HIGH, SkillRisk.CRITICAL}
            or scan.findings
            else SkillImportState.REVIEW_REQUIRED
        )
        record = ImportedSkill(skill_id, metadata, state, scan, permissions, str(destination), source_url, repository, commit)
        self._write_record(record)
        warnings = tuple(finding.detail for finding in scan.findings)
        return ImportResult(record, warnings)

    def approve_disabled(self, record: ImportedSkill) -> ImportedSkill:
        if record.scan.risk in {SkillRisk.HIGH, SkillRisk.CRITICAL}:
            raise PermissionError("high-risk skills require an explicit project-level review")
        updated = ImportedSkill(record.skill_id, record.metadata, SkillImportState.APPROVED_DISABLED, record.scan, record.permissions, record.quarantine_path, record.source_url, record.repository, record.commit, record.imported_at)
        self._write_record(updated)
        return updated

    def enable(self, record: ImportedSkill, *, human_approved: bool = False) -> ImportedSkill:
        """Enable a reviewed skill only after an explicit human decision."""
        if not human_approved:
            raise PermissionError("explicit human approval is required to enable a skill")
        if record.state is not SkillImportState.APPROVED_DISABLED:
            raise PermissionError("only an approved-disabled skill can be enabled")
        if record.scan.risk in {SkillRisk.HIGH, SkillRisk.CRITICAL}:
            raise PermissionError("high-risk skills cannot be enabled")
        updated = ImportedSkill(
            record.skill_id,
            record.metadata,
            SkillImportState.APPROVED_ENABLED,
            record.scan,
            record.permissions,
            record.quarantine_path,
            record.source_url,
            record.repository,
            record.commit,
            record.imported_at,
        )
        self._write_record(updated)
        return updated

    def _copy_safe(self, source: Path, destination: Path) -> None:
        for path in source.rglob("*"):
            if path.is_symlink():
                raise SkillParseError("symlinks are not accepted")
            relative = path.relative_to(source)
            target = destination / relative
            if not _is_relative_to(target.resolve(strict=False), destination.resolve()):
                raise SkillParseError("path traversal detected")
        shutil.copytree(source, destination, symlinks=False)

    @staticmethod
    def _write_record(record: ImportedSkill) -> None:
        destination = Path(record.quarantine_path) / ".lco-skill-record.json"
        destination.write_text(json.dumps(record.as_dict(), indent=2, sort_keys=True), encoding="utf-8")


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
