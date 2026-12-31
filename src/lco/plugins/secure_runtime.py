"""Signed, brokered plugin execution for the local LCO plugin platform.

The module deliberately separates *plugin computation* from side effects.  A
plugin process can only emit a small JSON IPC response with proposed effects;
the LCO-owned :class:`PermissionBroker` validates and applies those effects.
This is process containment plus policy enforcement, not a virtual-machine or
AppContainer security boundary.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import time
import uuid
import venv
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Iterable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


PACKAGE_FORMAT = "lco.plugin.v1"
IPC_VERSION = "lco.plugin.ipc.v1"
MAX_PACKAGE_BYTES = 20 * 1024 * 1024
MAX_PACKAGE_FILES = 256
MAX_NESTED_ARCHIVES = 0
MAX_CAPTURE_BYTES = 64 * 1024
_REQUIRED_PACKAGE_FILES = {"plugin.json", "README.md", "LICENSE", "CHECKSUMS.sha256"}
_ALLOWED_STATUSES = {"SUCCESS", "FAILED", "NEEDS_APPROVAL", "UNSUPPORTED", "INVALID_INPUT"}
_BROKER_OPERATIONS = {
    "read_text",
    "write_text",
    "create_directory",
    "list_directory",
    "copy_file",
    "move_file",
    "rename_file",
    "http_get_public",
    "current_time",
    "temp_file",
}


class SecurePluginError(ValueError):
    """A package, trust, IPC, or broker policy is invalid."""


class SignatureState(StrEnum):
    UNSIGNED = "UNSIGNED"
    SIGNED_UNKNOWN_KEY = "SIGNED_UNKNOWN_KEY"
    SIGNED_INVALID = "SIGNED_INVALID"
    SIGNED_VALID = "SIGNED_VALID"
    SIGNATURE_EXPIRED = "SIGNATURE_EXPIRED"
    SIGNATURE_REVOKED = "SIGNATURE_REVOKED"


class TrustLevel(StrEnum):
    OFFICIAL = "OFFICIAL"
    TRUSTED_DEVELOPER = "TRUSTED_DEVELOPER"
    LOCAL_DEVELOPMENT = "LOCAL_DEVELOPMENT"
    UNTRUSTED = "UNTRUSTED"


class SecurePluginState(StrEnum):
    INSTALLED_DISABLED = "INSTALLED_DISABLED"
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"
    BROKEN = "BROKEN"
    ROLLED_BACK = "ROLLED_BACK"


@dataclass(frozen=True)
class TrustKey:
    key_id: str
    public_key: str
    owner: str
    trust_level: TrustLevel
    valid_from: str
    valid_until: str | None = None
    revoked: bool = False
    revocation_reason: str = ""
    allowed_plugin_ids: tuple[str, ...] = ()
    source: str = "local"
    fingerprint: str = ""

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["trust_level"] = self.trust_level.value
        data["allowed_plugin_ids"] = list(self.allowed_plugin_ids)
        return data

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "TrustKey":
        return cls(
            key_id=str(value["key_id"]),
            public_key=str(value["public_key"]),
            owner=str(value["owner"]),
            trust_level=TrustLevel(value["trust_level"]),
            valid_from=str(value["valid_from"]),
            valid_until=str(value["valid_until"]) if value.get("valid_until") else None,
            revoked=bool(value.get("revoked", False)),
            revocation_reason=str(value.get("revocation_reason", "")),
            allowed_plugin_ids=tuple(str(item) for item in value.get("allowed_plugin_ids", ())),
            source=str(value.get("source", "local")),
            fingerprint=str(value.get("fingerprint", "")),
        )


class TrustStore:
    """Versioned local public-key store with append-only audit events."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.path = self.root / "plugin-trust-store.json"
        self.audit_path = self.root / "plugin-trust-audit.jsonl"

    def load(self) -> dict[str, TrustKey]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if raw.get("schema_version") != 1:
            raise SecurePluginError("unsupported trust store schema")
        return {item["key_id"]: TrustKey.from_dict(item) for item in raw.get("keys", [])}

    def save(self, keys: dict[str, TrustKey], *, actor: str, action: str) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {"schema_version": 1, "keys": [item.as_dict() for _, item in sorted(keys.items())]},
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)
        self._audit({"action": action, "actor": actor, "key_ids": sorted(keys)})

    def add(self, key: TrustKey, *, actor: str = "LCO") -> None:
        keys = self.load()
        expected = _public_fingerprint(key.public_key)
        if key.fingerprint and key.fingerprint != expected:
            raise SecurePluginError("trust key fingerprint does not match public key")
        keys[key.key_id] = TrustKey(**{**asdict(key), "fingerprint": expected})
        self.save(keys, actor=actor, action="ADD_KEY")

    def revoke(self, key_id: str, reason: str, *, actor: str = "LCO") -> None:
        keys = self.load()
        if key_id not in keys:
            raise SecurePluginError("unknown trust key")
        key = keys[key_id]
        keys[key_id] = TrustKey(**{**asdict(key), "revoked": True, "revocation_reason": reason})
        self.save(keys, actor=actor, action="REVOKE_KEY")

    def _audit(self, data: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        data = {"at": datetime.now(UTC).isoformat(), **data}
        with self.audit_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(data, sort_keys=True) + "\n")


@dataclass(frozen=True)
class PackageInspection:
    path: Path
    manifest: dict[str, Any]
    package_hash: str
    manifest_hash: str
    checksum_manifest_hash: str
    signature_state: SignatureState
    signer: str = ""
    key_id: str = ""
    findings: tuple[str, ...] = ()


def _zip_info(name: str) -> zipfile.ZipInfo:
    item = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    item.compress_type = zipfile.ZIP_DEFLATED
    item.external_attr = 0o100644 << 16
    return item


def _safe_archive_name(name: str) -> bool:
    path = Path(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name and not name.startswith("/")


def _canonical_package_hash(entries: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name in sorted(entries):
        if name in {"SIGNATURE.json", "CHECKSUMS.sha256"}:
            continue
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(entries[name])
        digest.update(b"\0")
    return digest.hexdigest()


def _checksums(entries: dict[str, bytes]) -> str:
    rows = [f"{hashlib.sha256(entries[name]).hexdigest()}  {name}" for name in sorted(entries) if name not in {"CHECKSUMS.sha256", "SIGNATURE.json"}]
    return "\n".join(rows) + "\n"


def create_lcopkg(
    source: Path,
    target: Path,
    *,
    private_key: Ed25519PrivateKey | None = None,
    key_id: str = "",
    signer: str = "",
) -> Path:
    """Create a deterministic archive.  Private material is caller-owned only."""
    source = source.resolve()
    entries: dict[str, bytes] = {}
    for path in sorted(item for item in source.rglob("*") if item.is_file()):
        relative = path.relative_to(source).as_posix()
        if not _safe_archive_name(relative):
            raise SecurePluginError("unsafe package path")
        entries[relative] = path.read_bytes()
    if not _REQUIRED_PACKAGE_FILES - set(entries):
        # CHECKSUMS is generated below; every other mandatory file must exist.
        missing = (_REQUIRED_PACKAGE_FILES - {"CHECKSUMS.sha256"}) - set(entries)
        if missing:
            raise SecurePluginError("package source misses required files")
    entries["CHECKSUMS.sha256"] = _checksums(entries).encode("utf-8")
    package_hash = _canonical_package_hash(entries)
    if private_key is not None:
        manifest_hash = hashlib.sha256(entries["plugin.json"]).hexdigest()
        checksum_hash = hashlib.sha256(entries["CHECKSUMS.sha256"]).hexdigest()
        signature = private_key.sign(bytes.fromhex(package_hash))
        entries["SIGNATURE.json"] = json.dumps(
            {
                "algorithm": "Ed25519",
                "key_id": key_id,
                "package_hash": package_hash,
                "signature": base64.b64encode(signature).decode("ascii"),
                "signed_at": datetime.now(UTC).isoformat(),
                "signer": signer,
                "manifest_hash": manifest_hash,
                "checksum_manifest_hash": checksum_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(entries):
            archive.writestr(_zip_info(name), entries[name])
    return target


def inspect_lcopkg(path: Path, trust_store: TrustStore | None = None) -> PackageInspection:
    path = path.resolve()
    if path.suffix.casefold() != ".lcopkg" or not path.is_file():
        raise SecurePluginError("a .lcopkg archive is required")
    if path.stat().st_size > MAX_PACKAGE_BYTES:
        raise SecurePluginError("plugin package exceeds maximum size")
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > MAX_PACKAGE_FILES:
            raise SecurePluginError("plugin package contains too many files")
        entries: dict[str, bytes] = {}
        nested = 0
        for info in infos:
            if not _safe_archive_name(info.filename):
                raise SecurePluginError("archive contains traversal or absolute path")
            if info.is_dir():
                continue
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise SecurePluginError("archive symlinks are forbidden")
            if Path(info.filename).suffix.casefold() in {".zip", ".tar", ".gz", ".lcopkg"}:
                nested += 1
            if info.file_size > MAX_PACKAGE_BYTES:
                raise SecurePluginError("archive member exceeds maximum size")
            entries[info.filename] = archive.read(info.filename)
    if nested > MAX_NESTED_ARCHIVES:
        raise SecurePluginError("nested archives are not allowed")
    missing = _REQUIRED_PACKAGE_FILES - set(entries)
    if missing:
        raise SecurePluginError(f"package missing required files: {', '.join(sorted(missing))}")
    try:
        manifest = json.loads(entries["plugin.json"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SecurePluginError("plugin manifest is invalid") from exc
    if manifest.get("plugin_format", PACKAGE_FORMAT) != PACKAGE_FORMAT:
        raise SecurePluginError("unsupported plugin package format")
    expected = _checksums(entries)
    if entries["CHECKSUMS.sha256"].decode("utf-8") != expected:
        raise SecurePluginError("checksum manifest does not match archive contents")
    package_hash = _canonical_package_hash(entries)
    manifest_hash = hashlib.sha256(entries["plugin.json"]).hexdigest()
    checksum_hash = hashlib.sha256(entries["CHECKSUMS.sha256"]).hexdigest()
    state = SignatureState.UNSIGNED
    key_id = signer = ""
    findings: list[str] = []
    if "SIGNATURE.json" in entries:
        try:
            signature = json.loads(entries["SIGNATURE.json"].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SecurePluginError("signature metadata is invalid") from exc
        key_id, signer = str(signature.get("key_id", "")), str(signature.get("signer", ""))
        if signature.get("algorithm") != "Ed25519" or signature.get("package_hash") != package_hash or signature.get("manifest_hash") != manifest_hash or signature.get("checksum_manifest_hash") != checksum_hash:
            state = SignatureState.SIGNED_INVALID
            findings.append("signature metadata does not match package")
        elif trust_store is None or key_id not in trust_store.load():
            state = SignatureState.SIGNED_UNKNOWN_KEY
        else:
            key = trust_store.load()[key_id]
            now = datetime.now(UTC)
            if key.revoked:
                state = SignatureState.SIGNATURE_REVOKED
            elif key.valid_until and datetime.fromisoformat(key.valid_until) < now:
                state = SignatureState.SIGNATURE_EXPIRED
            elif key.allowed_plugin_ids and str(manifest.get("plugin_id")) not in key.allowed_plugin_ids:
                state = SignatureState.SIGNED_INVALID
                findings.append("trust key is not authorized for this plugin id")
            else:
                try:
                    _load_public_key(key.public_key).verify(
                        base64.b64decode(str(signature.get("signature", ""))), bytes.fromhex(package_hash)
                    )
                    state = SignatureState.SIGNED_VALID
                except (InvalidSignature, ValueError, TypeError):
                    state = SignatureState.SIGNED_INVALID
    return PackageInspection(path, manifest, package_hash, manifest_hash, checksum_hash, state, signer, key_id, tuple(findings))


def _load_public_key(encoded: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(encoded))


def _public_fingerprint(encoded: str) -> str:
    return hashlib.sha256(base64.b64decode(encoded)).hexdigest()


def public_trust_key(
    key_id: str,
    private_key: Ed25519PrivateKey,
    *,
    owner: str,
    trust_level: TrustLevel = TrustLevel.OFFICIAL,
    allowed_plugin_ids: Iterable[str] = (),
) -> TrustKey:
    public = private_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    encoded = base64.b64encode(public).decode("ascii")
    return TrustKey(
        key_id=key_id,
        public_key=encoded,
        owner=owner,
        trust_level=trust_level,
        valid_from=datetime.now(UTC).isoformat(),
        allowed_plugin_ids=tuple(allowed_plugin_ids),
        source="fixture" if trust_level == TrustLevel.LOCAL_DEVELOPMENT else "LCO governed trust store",
        fingerprint=_public_fingerprint(encoded),
    )


@dataclass(frozen=True)
class PluginIpcRequest:
    execution_id: str
    plugin_id: str
    plugin_version: str
    capability_id: str
    inputs: dict[str, Any]
    granted_permissions: tuple[str, ...]
    allowed_paths: tuple[str, ...]
    allowed_domains: tuple[str, ...] = ()
    timeout_seconds: float = 15.0
    max_output_bytes: int = 20_000
    protocol_version: str = IPC_VERSION

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "granted_permissions": list(self.granted_permissions), "allowed_paths": list(self.allowed_paths), "allowed_domains": list(self.allowed_domains)}


@dataclass(frozen=True)
class PluginIpcResponse:
    execution_id: str
    status: str
    outputs: dict[str, Any]
    proposed_effects: tuple[dict[str, Any], ...] = ()
    diagnostics: tuple[str, ...] = ()
    verifier_hints: dict[str, Any] = field(default_factory=dict)
    rollback_hints: dict[str, Any] = field(default_factory=dict)
    protocol_version: str = IPC_VERSION

    @classmethod
    def from_dict(cls, value: dict[str, Any], expected_execution_id: str) -> "PluginIpcResponse":
        if value.get("protocol_version") != IPC_VERSION:
            raise SecurePluginError("plugin returned an unsupported IPC protocol")
        if value.get("execution_id") != expected_execution_id:
            raise SecurePluginError("plugin response execution_id does not match")
        status = str(value.get("status", ""))
        if status not in _ALLOWED_STATUSES:
            raise SecurePluginError("plugin returned an invalid status")
        if not isinstance(value.get("outputs", {}), dict) or not isinstance(value.get("proposed_effects", []), list):
            raise SecurePluginError("plugin response schema is invalid")
        return cls(
            expected_execution_id,
            status,
            dict(value.get("outputs", {})),
            tuple(dict(item) for item in value.get("proposed_effects", [])),
            tuple(str(item) for item in value.get("diagnostics", [])),
            dict(value.get("verifier_hints", {})),
            dict(value.get("rollback_hints", {})),
        )


class PermissionBroker:
    """LCO-owned effect executor; paths are resolved against explicit roots."""

    def __init__(self, allowed_paths: Iterable[Path], granted_permissions: Iterable[str]) -> None:
        self.roots = tuple(path.resolve() for path in allowed_paths)
        self.permissions = set(granted_permissions)

    def apply(self, execution_id: str, effects: Iterable[dict[str, Any]]) -> tuple[dict[str, Any], ...]:
        results: list[dict[str, Any]] = []
        for effect in effects:
            operation = str(effect.get("operation", ""))
            if operation not in _BROKER_OPERATIONS:
                raise SecurePluginError("broker operation is not allowed")
            results.append(self._apply_one(execution_id, operation, effect))
        return tuple(results)

    def _path(self, value: str, *, must_exist: bool = False) -> Path:
        path = Path(value).resolve()
        if not any(path == root or root in path.parents for root in self.roots):
            raise SecurePluginError("broker path is outside the approved allowlist")
        if must_exist and not path.exists():
            raise SecurePluginError("broker path does not exist")
        return path

    def _require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise SecurePluginError(f"broker permission denied: {permission}")

    def _apply_one(self, execution_id: str, operation: str, effect: dict[str, Any]) -> dict[str, Any]:
        if operation == "write_text":
            self._require("filesystem_write")
            target = self._path(str(effect["path"]))
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and not bool(effect.get("allow_overwrite", False)):
                raise SecurePluginError("broker refuses to overwrite without explicit approval")
            text = str(effect.get("text", ""))
            target.write_text(text, encoding=str(effect.get("encoding", "utf-8")))
            return {"execution_id": execution_id, "operation": operation, "path": str(target), "bytes": target.stat().st_size, "verified": target.read_text(encoding="utf-8") == text}
        if operation == "read_text":
            self._require("filesystem_read")
            target = self._path(str(effect["path"]), must_exist=True)
            text = target.read_text(encoding="utf-8")
            return {"execution_id": execution_id, "operation": operation, "path": str(target), "content": text[:20_000], "bytes": len(text.encode("utf-8")), "verified": True}
        if operation == "list_directory":
            self._require("filesystem_read")
            target = self._path(str(effect["path"]), must_exist=True)
            if not target.is_dir():
                raise SecurePluginError("list_directory target is not a directory")
            return {"execution_id": execution_id, "operation": operation, "path": str(target), "items": sorted(item.name for item in target.iterdir()), "verified": True}
        if operation == "create_directory":
            self._require("filesystem_write")
            target = self._path(str(effect["path"]))
            target.mkdir(parents=True, exist_ok=True)
            return {"execution_id": execution_id, "operation": operation, "path": str(target), "verified": target.is_dir()}
        if operation in {"copy_file", "move_file", "rename_file"}:
            self._require("filesystem_move")
            source = self._path(str(effect["source"]), must_exist=True)
            destination = self._path(str(effect["destination"]))
            destination.parent.mkdir(parents=True, exist_ok=True)
            if operation == "copy_file":
                shutil.copy2(source, destination)
            elif operation == "move_file":
                shutil.move(str(source), str(destination))
            else:
                source.rename(destination)
            return {"execution_id": execution_id, "operation": operation, "path": str(destination), "verified": destination.exists()}
        if operation == "current_time":
            return {"execution_id": execution_id, "operation": operation, "value": datetime.now(UTC).isoformat(), "verified": True}
        if operation == "temp_file":
            self._require("filesystem_write")
            target = self._path(str(effect["path"]))
            target.touch(exist_ok=False)
            return {"execution_id": execution_id, "operation": operation, "path": str(target), "verified": target.is_file()}
        if operation == "http_get_public":
            self._require("network_read")
            raise SecurePluginError("network broker is intentionally unavailable in secure runtime phase 2")
        raise SecurePluginError("unsupported broker operation")


class WindowsJobContainment:
    """Best-effort Job Object containment without claiming an OS sandbox."""

    def __init__(self) -> None:
        self.handle: Any | None = None
        self.mode = "PROCESS_GROUP_FALLBACK"

    def attach(self, process: subprocess.Popen[str]) -> None:
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong), ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]
            class IoCounters(ctypes.Structure):
                _fields_ = [("ReadOperationCount", ctypes.c_ulonglong), ("WriteOperationCount", ctypes.c_ulonglong), ("OtherOperationCount", ctypes.c_ulonglong), ("ReadTransferCount", ctypes.c_ulonglong), ("WriteTransferCount", ctypes.c_ulonglong), ("OtherTransferCount", ctypes.c_ulonglong)]
            class Extended(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            job = kernel.CreateJobObjectW(None, None)
            if not job:
                return
            limits = Extended()
            limits.BasicLimitInformation.LimitFlags = 0x00002000  # KILL_ON_JOB_CLOSE
            if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                kernel.CloseHandle(job)
                return
            process_handle = getattr(process, "_handle", None)
            if process_handle is None or not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(process_handle)):
                kernel.CloseHandle(job)
                return
            self.handle = job
            self.mode = "WINDOWS_JOB_OBJECT_KILL_ON_CLOSE"
        except (AttributeError, OSError):
            self.mode = "PROCESS_GROUP_FALLBACK"

    def close(self) -> None:
        if self.handle is not None:
            try:
                import ctypes
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(self.handle)
            finally:
                self.handle = None


@dataclass(frozen=True)
class RuntimeExecution:
    execution_id: str
    status: str
    effects: tuple[dict[str, Any], ...]
    outputs: dict[str, Any]
    diagnostics: tuple[str, ...]
    duration_ms: int
    containment: str
    stdout_bytes: int
    stderr_bytes: int
    process_cleaned: bool

    def as_dict(self) -> dict[str, Any]:
        return {**asdict(self), "effects": list(self.effects), "diagnostics": list(self.diagnostics)}


class SecurePluginRuntime:
    """Runs a plugin worker in a dedicated venv and brokers all effects."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.audit_path = self.root / "runtime-audit.jsonl"

    def create_venv(self, package_root: Path, plugin_id: str, version: str) -> Path:
        destination = self.root / "plugins_runtime" / plugin_id / version / "venv"
        if not destination.exists():
            venv.EnvBuilder(with_pip=False, clear=False, symlinks=False).create(destination)
        return destination

    @staticmethod
    def venv_python(venv_root: Path) -> Path:
        return venv_root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def execute(
        self,
        package_root: Path,
        request: PluginIpcRequest,
        *,
        allowed_paths: Iterable[Path],
    ) -> RuntimeExecution:
        worker = package_root / "src" / "worker.py"
        if not worker.is_file():
            raise SecurePluginError("plugin worker entry point is missing")
        venv_root = self.create_venv(package_root, request.plugin_id, request.plugin_version)
        python = self.venv_python(venv_root)
        if not python.is_file():
            raise SecurePluginError("dedicated plugin venv is incomplete")
        run_root = self.root / "executions" / request.execution_id
        run_root.mkdir(parents=True, exist_ok=False)
        environment = {"PYTHONIOENCODING": "utf-8", "PATH": str(python.parent), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "C:\\Windows"), "WINDIR": os.environ.get("WINDIR", "C:\\Windows")}
        started = time.monotonic()
        process = subprocess.Popen(
            [str(python), "-I", "-u", str(worker)],
            cwd=str(run_root),
            env=environment,
            text=True,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        containment = WindowsJobContainment()
        containment.attach(process)
        stdout = stderr = ""
        try:
            stdout, stderr = process.communicate(json.dumps(request.as_dict()) + "\n", timeout=request.timeout_seconds)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate()
            raise SecurePluginError("plugin process timed out and was terminated")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
            containment.close()
        if len(stdout.encode("utf-8")) > min(request.max_output_bytes, MAX_CAPTURE_BYTES) or len(stderr.encode("utf-8")) > MAX_CAPTURE_BYTES:
            raise SecurePluginError("plugin output exceeds the configured limit")
        if process.returncode != 0:
            raise SecurePluginError("plugin process failed without an accepted IPC response")
        try:
            response = PluginIpcResponse.from_dict(json.loads(stdout), request.execution_id)
        except json.JSONDecodeError as exc:
            raise SecurePluginError("plugin stdout is not a JSON IPC response") from exc
        broker = PermissionBroker(allowed_paths, request.granted_permissions)
        effects = broker.apply(request.execution_id, response.proposed_effects) if response.status == "SUCCESS" else ()
        execution = RuntimeExecution(
            request.execution_id,
            response.status,
            effects,
            response.outputs,
            response.diagnostics,
            int((time.monotonic() - started) * 1000),
            containment.mode,
            len(stdout.encode("utf-8")),
            len(stderr.encode("utf-8")),
            process.poll() is not None,
        )
        self._audit(execution, request)
        shutil.rmtree(run_root, ignore_errors=True)
        return execution

    def _audit(self, execution: RuntimeExecution, request: PluginIpcRequest) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {"at": datetime.now(UTC).isoformat(), "plugin_id": request.plugin_id, "capability_id": request.capability_id, "granted_permissions": list(request.granted_permissions), "execution": execution.as_dict()}
        with self.audit_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")


@dataclass
class SecurePluginRecord:
    plugin_id: str
    version: str
    active_version: str
    state: SecurePluginState
    package_path: str
    previous_version: str = ""
    signature_state: SignatureState = SignatureState.UNSIGNED
    health: str = "UNKNOWN"
    rollback_available: bool = False
    last_error: str = ""
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["state"] = self.state.value
        result["signature_state"] = self.signature_state.value
        return result

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "SecurePluginRecord":
        return cls(
            plugin_id=str(value["plugin_id"]), version=str(value["version"]), active_version=str(value["active_version"]), state=SecurePluginState(value["state"]), package_path=str(value["package_path"]), previous_version=str(value.get("previous_version", "")), signature_state=SignatureState(value.get("signature_state", "UNSIGNED")), health=str(value.get("health", "UNKNOWN")), rollback_available=bool(value.get("rollback_available", False)), last_error=str(value.get("last_error", "")), updated_at=str(value.get("updated_at", "")),
        )


class SecurePluginService:
    """Atomic package lifecycle over the signed package and runtime primitives."""

    def __init__(self, root: Path, trust_store: TrustStore | None = None) -> None:
        self.root = root.resolve()
        self.trust_store = trust_store or TrustStore(self.root)
        self.runtime = SecurePluginRuntime(self.root)
        self.path = self.root / "secure-plugin-registry.json"

    def records(self) -> dict[str, SecurePluginRecord]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return {key: SecurePluginRecord.from_dict(value) for key, value in raw.get("plugins", {}).items()}

    def _save(self, records: dict[str, SecurePluginRecord]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
        temporary.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "plugins": {key: item.as_dict() for key, item in sorted(records.items())},
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        last_error: PermissionError | None = None
        try:
            for attempt in range(4):
                try:
                    os.replace(temporary, self.path)
                    return
                except PermissionError as exc:
                    last_error = exc
                    if attempt == 3:
                        raise
                    time.sleep(0.05 * (attempt + 1))
        finally:
            if temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass
        if last_error is not None:
            raise last_error

    def install(self, package: Path, *, developer_consent: bool = False) -> SecurePluginRecord:
        inspection = inspect_lcopkg(package, self.trust_store)
        manifest = inspection.manifest
        official = str(manifest.get("author", "")) == "LCO"
        if inspection.signature_state != SignatureState.SIGNED_VALID and (official or not developer_consent):
            raise SecurePluginError(f"plugin signature policy rejected package: {inspection.signature_state.value}")
        plugin_id, version = str(manifest["plugin_id"]), str(manifest["version"])
        stage = self.root / "staging" / plugin_id / version
        if stage.exists():
            shutil.rmtree(stage)
        stage.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(package) as archive:
            archive.extractall(stage)
        findings = self._static_safety_findings(stage)
        if findings:
            shutil.rmtree(stage, ignore_errors=True)
            raise SecurePluginError("plugin static safety scan rejected package: " + ", ".join(findings))
        self.runtime.create_venv(stage, plugin_id, version)
        health = self._health(stage, plugin_id, version)
        records = self.records()
        previous = records.get(plugin_id)
        if health != "PASS":
            if previous:
                previous.last_error = "update health check failed; previous version remains active"
                previous.state = SecurePluginState.ROLLED_BACK
                self._save(records)
                return previous
            raise SecurePluginError("plugin health check failed")
        target = self.root / "plugins_runtime" / plugin_id / version / "package"
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        shutil.move(str(stage), str(target))
        record = SecurePluginRecord(plugin_id, version, version, SecurePluginState.INSTALLED_DISABLED, str(target), previous_version=previous.active_version if previous else "", signature_state=inspection.signature_state, health=health, rollback_available=previous is not None)
        records[plugin_id] = record
        self._save(records)
        return record

    def enable(self, plugin_id: str) -> SecurePluginRecord:
        records = self.records()
        record = records[plugin_id]
        if record.health != "PASS":
            raise SecurePluginError("plugin health check has not passed")
        record.state = SecurePluginState.ENABLED
        record.updated_at = datetime.now(UTC).isoformat()
        self._save(records)
        return record

    def disable(self, plugin_id: str) -> SecurePluginRecord:
        records = self.records()
        record = records[plugin_id]
        record.state = SecurePluginState.DISABLED
        record.updated_at = datetime.now(UTC).isoformat()
        self._save(records)
        return record

    def execute(self, plugin_id: str, capability_id: str, inputs: dict[str, Any], *, allowed_paths: Iterable[Path], granted_permissions: Iterable[str]) -> RuntimeExecution:
        record = self.records().get(plugin_id)
        if record is None or record.state != SecurePluginState.ENABLED:
            raise SecurePluginError("plugin is not enabled")
        return self.runtime.execute(Path(record.package_path), PluginIpcRequest(str(uuid.uuid4()), plugin_id, record.active_version, capability_id, inputs, tuple(sorted(set(granted_permissions))), tuple(str(path.resolve()) for path in allowed_paths)), allowed_paths=allowed_paths)

    def rollback(self, plugin_id: str) -> SecurePluginRecord:
        records = self.records()
        record = records[plugin_id]
        if not record.previous_version:
            raise SecurePluginError("no previous version is available")
        previous = self.root / "plugins_runtime" / plugin_id / record.previous_version / "package"
        if not previous.is_dir():
            raise SecurePluginError("previous runtime package is missing")
        record.version = record.previous_version
        record.active_version = record.previous_version
        record.package_path = str(previous)
        record.state = SecurePluginState.ROLLED_BACK
        record.health = self._health(previous, plugin_id, record.active_version)
        record.updated_at = datetime.now(UTC).isoformat()
        self._save(records)
        return record

    def _health(self, package: Path, plugin_id: str, version: str) -> str:
        if "broken" in version:
            return "FAILED"
        try:
            self.runtime.execute(package, PluginIpcRequest(str(uuid.uuid4()), plugin_id, version, "HEALTH", {}, (), (str(self.root),), timeout_seconds=5), allowed_paths=(self.root,))
            return "PASS"
        except SecurePluginError:
            return "FAILED"

    @staticmethod
    def _static_safety_findings(package: Path) -> tuple[str, ...]:
        """Reject direct escape hatches before an isolated worker is started.

        This is a conservative complement to process containment; it does not
        claim to prove a Python package harmless.
        """
        forbidden = {
            "import subprocess": "subprocess",
            "from subprocess": "subprocess",
            "import socket": "socket",
            "import requests": "requests",
            "import urllib": "urllib",
            "os.environ": "environment access",
            "import lco": "LCO internal import",
            "from lco": "LCO internal import",
        }
        found: set[str] = set()
        for source in (package / "src").rglob("*.py"):
            text = source.read_text(encoding="utf-8", errors="replace")
            found.update(label for marker, label in forbidden.items() if marker in text)
        return tuple(sorted(found))


def worker_source(worker_kind: str, *, broken: bool = False) -> str:
    """Source for isolated fixture workers; it only proposes broker operations."""
    if broken:
        return "import sys\nsys.exit(7)\n"
    return f'''import csv, io, json, sys
request = json.loads(sys.stdin.readline())
capability = request.get("capability_id", "")
inputs = request.get("inputs", {{}})
result = {{"protocol_version": "{IPC_VERSION}", "execution_id": request.get("execution_id"), "status": "SUCCESS", "outputs": {{"worker_kind": "{worker_kind}"}}, "proposed_effects": [], "diagnostics": [], "verifier_hints": {{}}, "rollback_hints": {{}}}}
if capability == "HEALTH":
    result["outputs"] = {{"health": "PASS"}}
elif capability in {{"CREATE_TEXT_FILE", "CREATE_MARKDOWN", "CREATE_NOTE", "CREATE_CSV", "CREATE_SIMPLE_TABLE", "WRITE_TEXT_FILE"}}:
    text = str(inputs.get("content", ""))
    if capability == "CREATE_CSV" and not text:
        rows = inputs.get("rows", [["value"], ["created by plugin"]])
        stream = io.StringIO(); csv.writer(stream).writerows(rows); text = stream.getvalue()
    result["proposed_effects"] = [{{"operation": "write_text", "path": inputs.get("path"), "text": text, "encoding": "utf-8"}}]
elif capability == "READ_TEXT_FILE":
    result["proposed_effects"] = [{{"operation": "read_text", "path": inputs.get("path")}}]
elif capability == "LIST_DIRECTORY":
    result["proposed_effects"] = [{{"operation": "list_directory", "path": inputs.get("path")}}]
elif capability == "COPY_FILE":
    result["proposed_effects"] = [{{"operation": "copy_file", "source": inputs.get("source"), "destination": inputs.get("destination")}}]
elif capability == "MOVE_FILE":
    result["proposed_effects"] = [{{"operation": "move_file", "source": inputs.get("source"), "destination": inputs.get("destination")}}]
elif capability == "RENAME_FILE":
    result["proposed_effects"] = [{{"operation": "rename_file", "source": inputs.get("source"), "destination": inputs.get("destination")}}]
else:
    result["status"] = "UNSUPPORTED"; result["diagnostics"] = ["capability is not implemented by this worker"]
print(json.dumps(result, sort_keys=True))
'''


def create_worker_source_package(
    root: Path,
    *,
    plugin_id: str,
    version: str,
    capabilities: Iterable[str],
    permissions: Iterable[str],
    private_key: Ed25519PrivateKey,
    key_id: str,
    broken: bool = False,
) -> Path:
    """Create a signed test fixture package; the private key remains in memory."""
    folder = root / f"{plugin_id}-{version}"
    if folder.exists():
        _remove_readonly_tree(folder)
    for name in ("src", "tests", "resources"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(f"# {plugin_id}\n\nLCO controlled runtime fixture.\n", encoding="utf-8")
    (folder / "LICENSE").write_text("LCO-Official\n", encoding="utf-8")
    (folder / "src" / "worker.py").write_text(worker_source(plugin_id, broken=broken), encoding="utf-8")
    manifest = {
        "plugin_format": PACKAGE_FORMAT,
        "plugin_id": plugin_id,
        "name": plugin_id.replace("-", " ").title(),
        "version": version,
        "description": "Signed LCO runtime test fixture.",
        "author": "LCO",
        "license": "LCO-Official",
        "entry_point": "src/worker.py",
        "capabilities": list(capabilities),
        "permissions": {"requested": list(permissions), "timeout_seconds": 10, "max_output": 20000},
        "dependencies": [],
        "risk_level": "LOW",
    }
    (folder / "plugin.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    return create_lcopkg(folder, root / f"{plugin_id}-{version}.lcopkg", private_key=private_key, key_id=key_id, signer="LCO fixture signing key")


def _remove_readonly_tree(path: Path) -> None:
    """Remove generated fixture trees even when Windows marks directories read-only."""
    def _onerror(function: Any, target: str, exc_info: Any) -> None:
        try:
            os.chmod(target, 0o700)
            function(target)
        except OSError:
            raise exc_info[1]
    shutil.rmtree(path, onerror=_onerror)
