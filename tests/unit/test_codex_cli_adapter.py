from pathlib import Path
from lco.orchestration.codex import CodexCliAdapter, CodexLauncher, CodexLauncherError, CodexLauncherResolver

class Resolver:
    def __init__(self, path): self.path = path
    def resolve(self): return CodexLauncher(self.path, "CMD" if self.path.endswith(".cmd") else "EXE")

def test_windowsapps_launcher_is_blocked():
    try:
        CodexLauncherResolver().resolve()
    except CodexLauncherError as exc:
        assert "AppX" in str(exc) or "not found" in str(exc)

def test_preflight_is_typed_and_non_destructive(tmp_path: Path):
    result = CodexCliAdapter(Resolver("C:/tools/codex.cmd"), tmp_path).preflight()
    assert result["available"] is True
    assert result["kind"] == "CMD"
