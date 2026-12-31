from __future__ import annotations
from .execution_controller import ExecutionPlan

class ProviderDispatcher:
    """Prepares provider routing only; never starts a provider."""
    def dispatch(self, plan: ExecutionPlan) -> str:
        return "LOCAL_READY" if plan.mode == "LOCAL" else "DELEGATION_REQUIRES_CONSENT"
