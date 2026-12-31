# RECONSTRUCTED ENGINEERING FILE
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: test_dependency_graph_chapter_8_3.py.

from enum import StrEnum

class DependencyNodeKind(StrEnum):
    REPOSITORY = "REPOSITORY"
    PACKAGE = "PACKAGE"
    FILE = "FILE"
    MODULE = "MODULE"
    CLASS = "CLASS"
    FUNCTION = "FUNCTION"
    METHOD = "METHOD"
    SYMBOL = "SYMBOL"

class DependencyEdgeKind(StrEnum):
    IMPORTS = "IMPORTS"
    CALLS = "CALLS"
    INHERITS = "INHERITS"
    IMPLEMENTS = "IMPLEMENTS"
    REFERENCES = "REFERENCES"
    CONTAINS = "CONTAINS"
    DEPENDS_ON = "DEPENDS_ON"
