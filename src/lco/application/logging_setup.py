from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure_logging(directory: str | Path, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("lco")
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    target = Path(directory) / "lco.log"
    if any(getattr(item, "baseFilename", "") == str(target) for item in logger.handlers):
        return logger
    try:
        path = Path(directory)
        path.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(path / "lco.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    except OSError:
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logger.addHandler(handler)
    return logger
