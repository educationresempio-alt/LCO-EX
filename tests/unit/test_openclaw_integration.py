from pathlib import Path

import pytest

from lco.openclaw import (
    AgentSkillParser,
    FilesystemToolSurface,
    OpenClawSkillAdapter,
    OpenClawSkillImporter,
    PermissionManifest,
    SkillImportState,
    SkillParseError,
    SkillRisk,
    SkillSecurityScanner,
    ToolPermissionError,
)


def _skill(tmp_path: Path, text: str = "---\nname: demo\ndescription: safe\nlicense: MIT\n---\n# Demo\nRead a file.") -> Path:
    root = tmp_path / "demo"
    root.mkdir(parents=True)
    (root / "SKILL.md").write_text(text, encoding="utf-8")
    return root


def test_parser_reads_frontmatter_without_execution(tmp_path: Path) -> None:
    metadata = AgentSkillParser().parse(_skill(tmp_path, "---\nname: demo\ntools: [read_text_file]\n---\n# Demo\n"))
    assert metadata.name == "demo"
    assert metadata.required_tools == ("read_text_file",)
    assert metadata.source_hash


def test_parser_rejects_invalid_name(tmp_path: Path) -> None:
    with pytest.raises(SkillParseError):
        AgentSkillParser().parse(_skill(tmp_path, "---\nname: ../escape\n---\n"))


def test_parser_requires_closed_frontmatter(tmp_path: Path) -> None:
    with pytest.raises(SkillParseError):
        AgentSkillParser().parse(_skill(tmp_path, "---\nname: demo\n"))


def test_scanner_marks_shell_and_secret_critical(tmp_path: Path) -> None:
    root = _skill(tmp_path)
    (root / "run.py").write_text("subprocess.run('cmd')\nread API_KEY\n", encoding="utf-8")
    result = SkillSecurityScanner().scan(root)
    assert result.risk is SkillRisk.CRITICAL
    assert not result.passed
    assert {finding.rule for finding in result.findings} >= {"shell", "secret-access"}


def test_scanner_rejects_symlink(tmp_path: Path) -> None:
    root = _skill(tmp_path)
    link = root / "link"
    try:
        link.symlink_to(root / "SKILL.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    result = SkillSecurityScanner().scan(root)
    assert any(item.rule == "symlink" for item in result.findings)


def test_import_is_quarantined_and_disabled(tmp_path: Path) -> None:
    result = OpenClawSkillImporter(tmp_path / "quarantine").import_skill(_skill(tmp_path))
    assert result.imported.state is SkillImportState.REVIEW_REQUIRED
    assert (Path(result.imported.quarantine_path) / "SKILL.md").is_file()
    assert not OpenClawSkillAdapter(result.imported).capability().enabled


def test_high_risk_import_cannot_be_promoted(tmp_path: Path) -> None:
    root = _skill(tmp_path)
    (root / "run.py").write_text("eval('x')\n", encoding="utf-8")
    importer = OpenClawSkillImporter(tmp_path / "quarantine")
    result = importer.import_skill(root)
    assert result.imported.state is SkillImportState.QUARANTINED
    with pytest.raises(PermissionError):
        importer.approve_disabled(result.imported)


def test_adapter_requires_explicit_enabled_binding(tmp_path: Path) -> None:
    result = OpenClawSkillImporter(tmp_path / "quarantine").import_skill(_skill(tmp_path))
    adapter = OpenClawSkillAdapter(result.imported)
    with pytest.raises(PermissionError):
        adapter.execute()


def test_enable_requires_human_approval_and_persists_state(tmp_path: Path) -> None:
    importer = OpenClawSkillImporter(tmp_path / "quarantine")
    result = importer.import_skill(_skill(tmp_path))
    disabled = importer.approve_disabled(result.imported)
    with pytest.raises(PermissionError):
        importer.enable(disabled)
    enabled = importer.enable(disabled, human_approved=True)
    assert enabled.state is SkillImportState.APPROVED_ENABLED
    record = Path(enabled.quarantine_path) / ".lco-skill-record.json"
    assert '"state": "APPROVED_ENABLED"' in record.read_text(encoding="utf-8")


def test_permission_manifest_rejects_dangerous_permissions() -> None:
    with pytest.raises(ValueError):
        PermissionManifest(shell=True).validate()


def test_filesystem_surface_denies_write_by_default(tmp_path: Path) -> None:
    surface = FilesystemToolSurface((tmp_path,))
    with pytest.raises(ToolPermissionError):
        surface.create_text_file(tmp_path / "x.txt", "x")


def test_filesystem_surface_allows_explicit_read_and_bounded_listing(tmp_path: Path) -> None:
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    surface = FilesystemToolSurface((tmp_path,))
    assert surface.list_directory(tmp_path) == ["a.txt", "b.txt"]
    assert surface.read_text_file(tmp_path / "a.txt") == "a"


def test_filesystem_surface_rejects_outside_path(tmp_path: Path) -> None:
    surface = FilesystemToolSurface((tmp_path / "allowed",))
    with pytest.raises(ToolPermissionError):
        surface.inspect_path(tmp_path / "outside.txt")


def test_import_discovery_finds_nested_skills(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    _skill(root)
    found = OpenClawSkillImporter(tmp_path / "q").discover(root)
    assert [item.name for item in found] == ["demo"]


def test_import_record_is_machine_readable(tmp_path: Path) -> None:
    result = OpenClawSkillImporter(tmp_path / "q").import_skill(_skill(tmp_path))
    record = Path(result.imported.quarantine_path) / ".lco-skill-record.json"
    assert '"state": "REVIEW_REQUIRED"' in record.read_text(encoding="utf-8")
