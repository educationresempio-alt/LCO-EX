from __future__ import annotations

import os
import sys
from pathlib import Path
from collections.abc import Generator

import tkinter as tk
import pytest


SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

_BASE = Path(sys.base_prefix)
_TCL_LIBRARY = _BASE / "tcl" / "tcl8.6"
_TK_LIBRARY = _BASE / "tcl" / "tk8.6"
if _TCL_LIBRARY.exists():
    os.environ.setdefault("TCL_LIBRARY", str(_TCL_LIBRARY))
if _TK_LIBRARY.exists():
    os.environ.setdefault("TK_LIBRARY", str(_TK_LIBRARY))


@pytest.fixture(scope="session")
def tk_root() -> Generator[tk.Tk, None, None]:
    root = tk.Tk()
    root.withdraw()
    yield root
    root.destroy()
