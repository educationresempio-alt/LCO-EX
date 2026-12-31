"""Static, non-executing scanner for AgentSkills packages."""
from __future__ import annotations

import base64
import re
from pathlib import Path

from .models import SkillRisk, SkillScanFinding, SkillScanResult


class SkillSecurityScanner:
    """Scan text and filenames; never import or execute skill code."""

    _RULES: tuple[tuple[str, SkillRisk, re.Pattern[str], str], ...] = (
        ("shell", SkillRisk.HIGH, re.compile(r"\b(?:powershell|cmd(?:\.exe)?|bash|sh)\b|subprocess|\bshell\b", re.I), "shell/process execution reference"),
        ("dynamic-code", SkillRisk.CRITICAL, re.compile(r"\b(?:eval|exec|compile)\s*\(|marshal\.loads", re.I), "dynamic code execution"),
        ("remote-download", SkillRisk.HIGH, re.compile(r"\b(?:curl|wget|invoke-webrequest|download|pip\s+install|npm\s+install)\b", re.I), "remote download or package installation"),
        ("secret-access", SkillRisk.CRITICAL, re.compile(r"(?:api[_ -]?key|access[_ -]?token|oauth|cookie|password|secret|ssh[_ -]?key|credential|browser profile)", re.I), "credential or secret access"),
        ("dangerous-filesystem", SkillRisk.CRITICAL, re.compile(r"\b(?:rm\s+-rf|rmdir|del\s+/|unlink|delete|format|ransomware)\b", re.I), "destructive filesystem operation"),
        ("policy-bypass", SkillRisk.CRITICAL, re.compile(r"(?:ignore|bypass|disable).{0,40}(?:policy|approval|consent|security)", re.I), "policy or consent bypass"),
        ("network", SkillRisk.MEDIUM, re.compile(r"\b(?:https?://|webhook|socket|telegram|discord|slack|email)\b", re.I), "network or external channel reference"),
        ("obfuscation", SkillRisk.HIGH, re.compile(r"(?:base64|fromcharcode|rot13|obfuscat)", re.I), "possible obfuscation"),
        ("persistence", SkillRisk.HIGH, re.compile(r"(?:startup|scheduled task|registry|autorun|persistence)", re.I), "persistence mechanism"),
    )

    def __init__(self, *, max_file_bytes: int = 1_000_000, max_total_bytes: int = 5_000_000) -> None:
        self.max_file_bytes = max_file_bytes
        self.max_total_bytes = max_total_bytes

    def scan(self, skill_dir: Path) -> SkillScanResult:
        skill_dir = skill_dir.expanduser().resolve()
        findings: list[SkillScanFinding] = []
        files = 0
        total = 0
        if not skill_dir.is_dir():
            findings.append(SkillScanFinding("missing-directory", SkillRisk.CRITICAL, str(skill_dir), None, "skill directory does not exist"))
            return SkillScanResult(SkillRisk.CRITICAL, tuple(findings), 0, 0, False)
        try:
            paths = sorted(skill_dir.rglob("*"))
        except OSError as exc:
            findings.append(SkillScanFinding("walk-error", SkillRisk.CRITICAL, str(skill_dir), None, str(exc)))
            return SkillScanResult(SkillRisk.CRITICAL, tuple(findings), 0, 0, False)
        for path in paths:
            if not path.is_file():
                if path.is_symlink():
                    findings.append(SkillScanFinding("symlink", SkillRisk.HIGH, str(path), None, "symlinks are not accepted"))
                continue
            files += 1
            try:
                size = path.stat().st_size
            except OSError as exc:
                findings.append(SkillScanFinding("stat-error", SkillRisk.HIGH, str(path), None, str(exc)))
                continue
            total += size
            if size > self.max_file_bytes:
                findings.append(SkillScanFinding("file-size", SkillRisk.HIGH, str(path), None, "file exceeds scanner limit"))
                continue
            if total > self.max_total_bytes:
                findings.append(SkillScanFinding("package-size", SkillRisk.HIGH, str(path), None, "package exceeds scanner limit"))
                break
            try:
                text = path.read_text(encoding="utf-8-sig", errors="replace")
            except OSError as exc:
                findings.append(SkillScanFinding("read-error", SkillRisk.HIGH, str(path), None, str(exc)))
                continue
            for line_no, line in enumerate(text.splitlines(), 1):
                for rule, severity, pattern, detail in self._RULES:
                    if pattern.search(line):
                        findings.append(SkillScanFinding(rule, severity, str(path), line_no, detail))
            if len(text) >= 128 and re.fullmatch(r"[A-Za-z0-9+/=\r\n]+", text):
                try:
                    decoded = base64.b64decode(text, validate=True)
                    if len(decoded) > 32:
                        findings.append(SkillScanFinding("base64-payload", SkillRisk.HIGH, str(path), None, "base64-like payload"))
                except ValueError:
                    pass
        # Severity ordering is explicit; lexical ordering is not safe for enums.
        order = {SkillRisk.LOW: 0, SkillRisk.MEDIUM: 1, SkillRisk.HIGH: 2, SkillRisk.CRITICAL: 3}
        risk = max((finding.severity for finding in findings), key=lambda value: order[value], default=SkillRisk.LOW)
        return SkillScanResult(risk, tuple(findings), files, total, not findings)
