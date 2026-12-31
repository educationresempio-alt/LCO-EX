# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered test constructor contract.

from pathlib import Path
class LanguageDetector:
    def detect(self, path: Path | str) -> str:
        return 'python' if str(path).lower().endswith('.py') else 'unknown'
