# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: see recovery-evidence dossier.
# Not guaranteed to be byte-identical to the lost original.

class ReferenceResolver:
    """Resolve an imported module against the statically known module set."""

    def resolve(self, reference: str, modules: set[str]) -> str | None:
        return reference if reference in modules else None
