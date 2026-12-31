"""Governed, read-only supervision primitives for external projects.

The module deliberately separates evidence collection from execution.  It never
imports or runs code from the inspected project and persists only redacted
metadata under the LCO state directory.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any


class FindingStatus(StrEnum):
    READY_FOR_DIAGNOSIS = "READY_FOR_DIAGNOSIS"
    BLOCKED_HUMAN_ACTION = "BLOCKED_HUMAN_ACTION"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"


class FindingOrigin(StrEnum):
    STATIC_PROBE = "STATIC_PROBE"
    HUMAN_VALIDATION = "HUMAN_VALIDATION"
    QUALITY_GATE = "QUALITY_GATE"


@dataclass(frozen=True)
class ExternalProject:
    project_id: str
    root: Path
    product_type: str
    version: str
    supervision_mode: str = "supervised-development"
    repository_kind: str = "none"
    snapshot_mode: str = "file-manifest"

    def __post_init__(self) -> None:
        if not self.project_id or Path(self.project_id).name != self.project_id:
            raise ValueError("project_id must be a simple stable identifier")
        object.__setattr__(self, "root", self.root.expanduser().resolve())
        if not self.root.is_dir():
            raise ValueError(f"external project root does not exist: {self.root}")

    def as_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["root"] = str(self.root)
        return value


@dataclass(frozen=True)
class ProblemEvidence:
    evidence_id: str
    source: str
    detail: str
    fingerprint: str


@dataclass(frozen=True)
class ExternalFinding:
    finding_id: str
    title: str
    description: str
    status: FindingStatus
    origin: FindingOrigin
    evidence: tuple[ProblemEvidence, ...]
    acceptance: tuple[str, ...]
    dependencies: tuple[str, ...] = ()
    risk: str = "MEDIUM"
    human_action: str | None = None

    def as_dict(self) -> dict[str, object]:
        value = asdict(self)
        value["status"] = self.status.value
        value["origin"] = self.origin.value
        return value


@dataclass(frozen=True)
class ProjectProbeReport:
    project_id: str
    root: str
    version: str
    file_count: int
    python_files: int
    test_files: int
    entrypoints: tuple[str, ...]
    installers: tuple[str, ...]
    api_indicators: tuple[str, ...]
    git_available: bool
    excluded_sensitive_files: int


SENSITIVE_NAMES = {
    ".env",
    "surf_credentials.json",
    "credentials.json",
    "token.json",
    "cookies.json",
}
EXCLUDED_PARTS = {"node_modules", ".git", "__pycache__", ".venv", "venv", "logs", "backups", "screenshots", "dist", "downloads", "upload", ".cptr"}
EXCLUDED_EXTERNAL_SUFFIXES = {
    ".xlsx",
    ".xls",
    ".png",
    ".jpg",
    ".jpeg",
    ".log",
    ".pid",
    ".gz",
    ".zip",
    ".tar",
}


def _excluded_external_file(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root)
    except ValueError:
        return True
    name = path.name.casefold()
    return (
        path.is_symlink()
        or any(part.casefold() in EXCLUDED_PARTS for part in relative.parts)
        or name in SENSITIVE_NAMES
        or "credential" in name
        or "token" in name
        or "screenshot" in name
        or "backup" in name
        or path.suffix.casefold() in EXCLUDED_EXTERNAL_SUFFIXES
        or (path.is_file() and path.stat().st_size > 25 * 1024 * 1024)
    )


def _walk_external_files(root: Path) -> tuple[tuple[Path, ...], int]:
    files: list[Path] = []
    excluded = 0
    for current, directories, names in os.walk(root, topdown=True, followlinks=False):
        kept: list[str] = []
        for directory in directories:
            candidate = Path(current) / directory
            if directory.casefold() in EXCLUDED_PARTS or candidate.is_symlink():
                excluded += 1
            else:
                kept.append(directory)
        directories[:] = kept
        for name in names:
            path = Path(current) / name
            if _excluded_external_file(path, root):
                excluded += 1
            else:
                files.append(path)
    return tuple(files), excluded


def _stable(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


class ExternalProjectProbe:
    """Collects bounded metadata without reading secrets or executing files."""

    def __init__(self, project: ExternalProject) -> None:
        self.project = project

    def _files(self) -> tuple[Path, ...]:
        return _walk_external_files(self.project.root)[0]

    def run(self) -> ProjectProbeReport:
        files = self._files()
        tests = tuple(str(p.relative_to(self.project.root)) for p in files if "test" in p.name.casefold())
        entry = tuple(str(p.relative_to(self.project.root)) for p in files if p.suffix.casefold() in {".py", ".ps1", ".bat", ".sh"} and p.name.casefold() in {"main.py", "server.py", "app.py", "start.sh", "start_agent.sh", "avvia_agent_ai_ifep.ps1"})
        installers = tuple(str(p.relative_to(self.project.root)) for p in files if "install" in p.name.casefold() or p.suffix.casefold() == ".exe")
        api = tuple(str(p.relative_to(self.project.root)) for p in files if any(term in p.name.casefold() for term in ("server", "api", "health", "endpoint")))
        version = self.project.version
        for candidate in ("VERSION.txt", "VERSION", "version.txt"):
            path = self.project.root / candidate
            if path.is_file():
                try:
                    value = path.read_text(encoding="utf-8").strip()
                except (OSError, UnicodeError):
                    value = ""
                if value and len(value) < 40:
                    version = value
                    break
        excluded = _walk_external_files(self.project.root)[1]
        return ProjectProbeReport(self.project.project_id, str(self.project.root), version, len(files), sum(p.suffix.casefold() == ".py" for p in files), len(tests), entry, installers, api, (self.project.root / ".git").exists(), excluded)


class ExternalManifest:
    """Deterministic SHA-256 manifest used when the external project has no Git."""

    @staticmethod
    def build(root: Path) -> dict[str, object]:
        root = root.resolve()
        records: list[dict[str, object]] = []
        for path in sorted(_walk_external_files(root)[0]):
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except (OSError, PermissionError):
                continue
            records.append({"path": str(path.relative_to(root)), "sha256": digest, "bytes": path.stat().st_size})
        return {"schema_version": "1", "root": str(root), "files": records}

    @staticmethod
    def changed(before: dict[str, Any], after: dict[str, Any]) -> dict[str, list[str]]:
        old = {str(item["path"]): str(item["sha256"]) for item in before.get("files", []) if isinstance(item, dict)}
        new = {str(item["path"]): str(item["sha256"]) for item in after.get("files", []) if isinstance(item, dict)}
        return {"added": sorted(set(new) - set(old)), "removed": sorted(set(old) - set(new)), "modified": sorted(k for k in set(old) & set(new) if old[k] != new[k])}


@dataclass(frozen=True)
class SanitizedWorkspaceResult:
    source: str
    destination: str
    copied_files: int
    excluded_files: int
    source_manifest_hash: str
    destination_manifest_hash: str
    identical: bool


class ExternalProjectWorkspace:
    """Creates a no-secret, no-symlink working copy without mutating the source."""

    @staticmethod
    def create_sanitized_copy(
        source: Path, destination: Path
    ) -> SanitizedWorkspaceResult:
        source = source.resolve()
        destination = destination.resolve()
        if not source.is_dir() or destination == source or destination.is_relative_to(source):
            raise ValueError("invalid external workspace paths")
        destination.mkdir(parents=True, exist_ok=True)
        copied = 0
        excluded = 0
        source_files, excluded = _walk_external_files(source)
        for path in source_files:
            relative = path.relative_to(source)
            target = (destination / relative).resolve()
            if not target.is_relative_to(destination):
                raise ValueError("external workspace traversal rejected")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            copied += 1
        source_manifest = ExternalManifest.build(source)
        destination_manifest = ExternalManifest.build(destination)
        source_records = source_manifest["files"]
        destination_records = destination_manifest["files"]
        source_digest = hashlib.sha256(
            json.dumps(source_records, sort_keys=True).encode("utf-8")
        ).hexdigest()
        destination_digest = hashlib.sha256(
            json.dumps(destination_records, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return SanitizedWorkspaceResult(
            str(source),
            str(destination),
            copied,
            excluded,
            source_digest,
            destination_digest,
            source_digest == destination_digest,
        )


class ExternalProjectRegistry:
    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / "external-projects.json"

    def load(self) -> dict[str, dict[str, object]]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def register(self, project: ExternalProject) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = self.load()
        data[project.project_id] = project.as_dict()
        self.path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


@dataclass(frozen=True)
class ServerSpecification:
    working_directory: Path
    module: str = "server_api:app"
    host: str = "127.0.0.1"
    port: int = 8088
    health_path: str = "/api/health"

    @property
    def health_url(self) -> str:
        return f"http://{self.host}:{self.port}{self.health_path}"

    def command(self) -> tuple[str, ...]:
        return (sys.executable, "-m", "uvicorn", self.module, "--host", self.host, "--port", str(self.port))


@dataclass(frozen=True)
class ServerHealthObservation:
    attempt: int
    status: str
    http_code: int | None
    response_preview: str
    duration_ms: float


@dataclass(frozen=True)
class ServerRunResult:
    status: str
    pid: int | None
    command: tuple[str, ...]
    working_directory: str
    health: tuple[ServerHealthObservation, ...]
    stdout_path: str
    stderr_path: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


class ExternalServerController:
    """Starts only the documented IFEP uvicorn entrypoint as a standard user."""

    def __init__(self, specification: ServerSpecification, state_dir: Path) -> None:
        self.specification = specification
        self.state_dir = state_dir
        self.process: subprocess.Popen[bytes] | None = None

    def health(self, attempts: int = 3, delay_seconds: float = 0.25) -> tuple[ServerHealthObservation, ...]:
        observations: list[ServerHealthObservation] = []
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            try:
                with urllib.request.urlopen(self.specification.health_url, timeout=3) as response:
                    body = response.read(512).decode("utf-8", errors="replace")
                    observations.append(ServerHealthObservation(attempt, "PASS", response.status, body, round((time.perf_counter() - started) * 1000, 2)))
            except (OSError, urllib.error.URLError) as exc:
                observations.append(ServerHealthObservation(attempt, "FAILED", None, type(exc).__name__, round((time.perf_counter() - started) * 1000, 2)))
            if attempt < attempts:
                time.sleep(delay_seconds)
        return tuple(observations)

    def start_and_verify(self, startup_timeout: float = 15.0) -> ServerRunResult:
        if not (self.specification.working_directory / "server_api.py").is_file():
            raise FileNotFoundError("documented IFEP server entrypoint is missing")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        stdout_path = self.state_dir / "server.stdout.log"
        stderr_path = self.state_dir / "server.stderr.log"
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with stdout_path.open("ab") as stdout, stderr_path.open("ab") as stderr:
            self.process = subprocess.Popen(
                self.specification.command(),
                cwd=self.specification.working_directory,
                stdout=stdout,
                stderr=stderr,
                creationflags=creation_flags,
            )
        deadline = time.monotonic() + startup_timeout
        observations: tuple[ServerHealthObservation, ...] = ()
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                break
            observations = self.health(attempts=1, delay_seconds=0)
            if observations[0].status == "PASS":
                observations = self.health(attempts=3)
                break
            time.sleep(0.5)
        status = "CERTIFIED" if len(observations) == 3 and all(item.status == "PASS" for item in observations) else "FAILED"
        result = ServerRunResult(status, self.process.pid if self.process.poll() is None else None, self.specification.command(), str(self.specification.working_directory), observations, str(stdout_path), str(stderr_path))
        (self.state_dir / "server-run.json").write_text(json.dumps(result.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
        return result

    def stop(self, timeout: float = 10.0) -> bool:
        if self.process is None or self.process.poll() is not None:
            return True
        self.process.terminate()
        try:
            self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        return self.process.poll() is not None

    def stop_recorded(self) -> bool:
        record = self.state_dir / "server-run.json"
        if not record.exists():
            return True
        payload = json.loads(record.read_text(encoding="utf-8"))
        pid = payload.get("pid")
        if not isinstance(pid, int) or pid <= 0:
            return True
        if os.name == "nt":
            completed = subprocess.run(
                ("taskkill.exe", "/PID", str(pid), "/T", "/F"),
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return completed.returncode == 0 or "not found" in completed.stderr.casefold()
        try:
            os.kill(pid, 15)
        except ProcessLookupError:
            return True
        return True


def initial_findings(project: ExternalProject, report: ProjectProbeReport) -> tuple[ExternalFinding, ...]:
    root = str(project.root)
    install_evidence = ProblemEvidence("IFEP-INSTALL-001-E1", "installation", "Program Files installation has not been verified without UAC", _stable(root + "|program-files|uac"))
    api_detail = "server/API indicators: " + ", ".join(report.api_indicators[:8]) if report.api_indicators else "no server/API indicator was found in the bounded probe"
    api_evidence = ProblemEvidence("IFEP-API-001-E1", "static-probe", api_detail, _stable(root + "|api|" + api_detail))
    return (
        ExternalFinding("IFEP-INSTALL-001", "Program Files installation unverified", "The elevated installation path requires a human UAC validation.", FindingStatus.BLOCKED_HUMAN_ACTION, FindingOrigin.STATIC_PROBE, (install_evidence,), ("A human verifies install, launcher, upgrade and uninstall in Program Files.",), risk="HIGH", human_action="Run the signed installer interactively and record the result; LCO will not request elevation."),
        ExternalFinding("IFEP-API-001", "Server API availability requires diagnosis", "The external project exposes server/API-related artifacts but no network call is made by this probe.", FindingStatus.READY_FOR_DIAGNOSIS, FindingOrigin.STATIC_PROBE, (api_evidence,), ("Identify the documented local endpoint; perform only an approved read-only health check; record reachable/unreachable.",), risk="MEDIUM"),
    )
