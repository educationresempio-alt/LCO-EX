# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: recovered tests and import-gap analysis.
# Not guaranteed to be byte-identical to the lost original.

class LCOError(Exception):
    """Base error for the reconstructed domain contracts."""

class GraphValidationError(LCOError): pass
class DependencyGraphValidationError(GraphValidationError): pass
class PersistenceError(LCOError): pass
class FinalizationValidationError(LCOError): pass
class InconsistentGraphStateError(GraphValidationError): pass
class InvalidStateTransitionError(LCOError): pass
class MonitorValidationError(LCOError): pass
class VerificationExecutionError(LCOError): pass
class VerificationValidationError(LCOError): pass
