from dataclasses import dataclass
from pathlib import Path
import tempfile


@dataclass
class TestEnvironment:
    root: Path
    profile: Path

    @classmethod
    def create(cls) -> "TestEnvironment":
        root = Path(tempfile.mkdtemp(prefix="lco-oc10-"))
        profile = root / "profile"
        profile.mkdir()
        return cls(root, profile)

    def cleanup(self) -> None:
        for path in sorted(self.root.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink(missing_ok=True)
            elif path.is_dir():
                path.rmdir()
        self.root.rmdir()
