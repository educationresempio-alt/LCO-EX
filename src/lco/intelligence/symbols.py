# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered test constructor contract and AST symbol requirements.

import ast
class SymbolExtractor:
    def extract(self, tree: ast.AST) -> list[str]:
        return [n.name for n in ast.walk(tree) if isinstance(n,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef))]
