"""Small filesystem tool surface with explicit roots and no shell/network."""
from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path


class ToolPermissionError(PermissionError):
    pass


class FilesystemToolSurface:
    def __init__(self, allowed_roots: tuple[Path, ...], *, allow_write: bool = False) -> None:
        self.allowed_roots = tuple(path.expanduser().resolve() for path in allowed_roots)
        self.allow_write = allow_write

    def _authorize(self, path: Path, *, write: bool = False) -> Path:
        candidate = path.expanduser().resolve(strict=False)
        if not any(_is_relative_to(candidate, root) for root in self.allowed_roots):
            raise ToolPermissionError("path is outside the filesystem allowlist")
        if write and not self.allow_write:
            raise ToolPermissionError("filesystem writes are disabled")
        return candidate

    def inspect_path(self, path: Path) -> dict[str, object]:
        target = self._authorize(path)
        return {"path": str(target), "exists": target.exists(), "directory": target.is_dir(), "file": target.is_file()}

    def list_directory(self, path: Path, *, recursive: bool = False) -> list[str]:
        target = self._authorize(path)
        if not target.is_dir():
            raise FileNotFoundError(str(target))
        if not recursive:
            return sorted(item.name for item in target.iterdir())
        entries: list[str] = []
        for item in sorted(target.rglob("*")):
            relative = item.relative_to(target).as_posix()
            if item.is_dir():
                entries.append(f"{relative}/")
            else:
                entries.append(relative)
        return entries

    def read_text_file(self, path: Path, *, max_chars: int = 100_000) -> str:
        target = self._authorize(path)
        if not target.is_file():
            raise FileNotFoundError(str(target))
        return target.read_text(encoding="utf-8")[:max_chars]

    def create_text_file(self, path: Path, content: str) -> Path:
        target = self._authorize(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            raise FileExistsError(str(target))
        target.write_text(content, encoding="utf-8", newline="\n")
        return target

    def write_text_file(self, path: Path, content: str) -> Path:
        target = self._authorize(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")
        return target

    def append_text_file(self, path: Path, content: str) -> Path:
        target = self._authorize(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        return target

    def create_markdown(self, path: Path, content: str) -> Path:
        return self.write_text_file(path, content)

    def create_json(self, path: Path, value: object) -> Path:
        return self.write_text_file(path, json.dumps(value, indent=2, sort_keys=True))

    def create_csv(self, path: Path, rows: list[dict[str, object]]) -> Path:
        target = self._authorize(path, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Preserve the explicit schema order supplied by the capability rather
        # than sorting names (for example ``Numero,Giorno`` in the weekly CSV).
        fields = list(rows[0]) if rows else []
        for row in rows:
            for key in row:
                if key not in fields:
                    fields.append(key)
        with target.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return target

    def copy_file(self, source: Path, destination: Path) -> Path:
        source = self._authorize(source)
        target = self._authorize(destination, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy2(source, target))

    def move_file(self, source: Path, destination: Path) -> Path:
        source = self._authorize(source, write=True)
        target = self._authorize(destination, write=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        return Path(shutil.move(source, target))

    def rename_file(self, source: Path, name: str) -> Path:
        source = self._authorize(source, write=True)
        if Path(name).name != name:
            raise ToolPermissionError("rename must stay in the same directory")
        return self.move_file(source, source.parent / name)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False
