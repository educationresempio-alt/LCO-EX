from __future__ import annotations

from pathlib import Path
import os
import sys
import traceback
from datetime import datetime


def _launcher_root() -> Path:
    return Path(__file__).resolve().parent


def _log_error(root: Path, exc: BaseException) -> None:
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    payload = (
        f"[{datetime.now().isoformat(timespec='seconds')}] launcher failure\n"
        + "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        + "\n"
    )
    (logs / "launcher-error.log").write_text(payload, encoding="utf-8")


def main() -> int:
    root = _launcher_root()
    os.chdir(root)
    os.environ.setdefault("LCO_INSTALL_ROOT", str(root))
    os.environ.setdefault("LCO_DATA_DIR", str(root.parent / "Data"))
    try:
        src = root / "src"
        if src.exists():
            sys.path.insert(0, str(src))
        from lco.ai.provider import PREFERRED_LOCAL_MODELS
        if not (os.environ.get("LCO_OLLAMA_MODEL") or os.environ.get("LCO_OLLAMA_ENDPOINT")
                or os.environ.get("LCO_CONFIG_PATH") or (Path.home() / ".lco" / "config.json").exists()):
            base = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
            library = base / "manifests" / "registry.ollama.ai" / "library"
            for model in PREFERRED_LOCAL_MODELS:
                name, tag = model.split(":", 1)
                if (library / name / tag).is_file():
                    os.environ["LCO_OLLAMA_MODEL"] = model
                    break
        from lco.gui import main as gui_main

        raise SystemExit(gui_main())
    except SystemExit:
        raise
    except BaseException as exc:
        _log_error(root, exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
