# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered test constructor contract.

import ast
class ASTBuilder:
    def build(self, source: str, filename: str='<unknown>') -> ast.AST:
        return ast.parse(source,filename=filename)
