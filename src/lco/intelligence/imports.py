# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered test constructor contract and import requirements.

import ast
from typing import Any
class ImportResolver:
    def resolve(self, tree: ast.AST) -> list[str]:
        values: list[str] = []
        for n in ast.walk(tree):
            if isinstance(n,ast.Import): values.extend(a.name for a in n.names)
            elif isinstance(n,ast.ImportFrom): values.append('.'*n.level+(n.module or ''))
        return list(dict.fromkeys(values))
