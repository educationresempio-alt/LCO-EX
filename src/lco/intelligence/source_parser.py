# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dependency_graph_chapter_8_3.py and AST contracts.

import ast
from pathlib import Path
from pydantic import BaseModel, Field

class ParsedSource(BaseModel):
    path: str
    module: str
    tree: object = None
    imports: list[str] = Field(default_factory=list)
    symbols: list[str] = Field(default_factory=list)

class SourceParser:
    def __init__(self, language_detector=None, ast_builder=None, symbol_extractor=None, import_resolver=None):
        self.language_detector=language_detector; self.ast_builder=ast_builder; self.symbol_extractor=symbol_extractor; self.import_resolver=import_resolver
    def parse(self, path: Path, root: Path) -> ParsedSource:
        text=path.read_text(encoding='utf-8'); tree=ast.parse(text,filename=str(path)); rel=path.relative_to(root).with_suffix(''); module='.'.join(rel.parts)
        imports=self.import_resolver.resolve(tree) if self.import_resolver else []
        symbols=self.symbol_extractor.extract(tree) if self.symbol_extractor else []
        return ParsedSource(path=str(path),module=module,tree=tree,imports=imports,symbols=symbols)
