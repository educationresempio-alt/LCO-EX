# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical_path_analyzer imports and duration contract.
from lco.core.critical_path_models import WorkflowDuration
class DurationEstimator:
    def estimate(self, plan, timings):
        if timings:
            return WorkflowDuration(minimum_duration=max((item.earliest_finish for item in timings.values()), default=0.0))
        nodes=getattr(plan, 'ordered_nodes', [])
        return WorkflowDuration(minimum_duration=sum(float(getattr(node, 'estimated_duration', 0.0)) for node in nodes))
