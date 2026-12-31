import json
import os
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from lco.core.exceptions import PersistenceError

ModelT = TypeVar("ModelT", bound=BaseModel)


class JsonFileRepository:
    def write(self, path: Path, value: BaseModel | dict[str, Any] | list[Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        try:
            data = value.model_dump(mode="json") if isinstance(value, BaseModel) else value
            with temporary.open("w", encoding="utf-8", newline="\n") as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        except (OSError, TypeError, ValueError) as exc:
            temporary.unlink(missing_ok=True)
            raise PersistenceError(f"Unable to persist data at {path}") from exc

    def read_model(self, path: Path, model_type: type[ModelT]) -> ModelT:
        if not path.exists():
            raise PersistenceError(f"Persisted file not found: {path}")
        try:
            return model_type.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError, ValueError) as exc:
            raise PersistenceError(f"Invalid persisted data: {path}") from exc

    def append_jsonl(self, path: Path, value: BaseModel) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(value.model_dump_json() + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            raise PersistenceError(f"Unable to append event at {path}") from exc
