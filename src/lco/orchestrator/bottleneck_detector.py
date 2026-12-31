# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: critical_path_analyzer imports and report contract.
from lco.core.critical_path_models import Bottleneck
class BottleneckDetector:
    def detect(self, graph, timings):
        if not timings:
            return []
        average=sum(item.duration for item in timings.values())/len(timings)
        return [Bottleneck(node_id=node_id, reason='critical duration above average', duration=item.duration)
                for node_id, item in sorted(timings.items())
                if item.critical and item.duration > average]
