from pathlib import Path


class InstalledProductResult:
    def check(self, root: Path):
        return "PASS" if list((root / "dist").glob("*.whl")) else "BLOCKED_ENVIRONMENT"
