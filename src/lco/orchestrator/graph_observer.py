# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: dynamic replanning event assertions.
from lco.core.events import Event
class GraphObserver:
    def __init__(self,bus=None): self.bus=bus
    def record(self,workflow_id,correlation_id,event_type,operation,succeeded=True,started=None):
        if self.bus: self.bus.publish(Event(event_type=event_type,payload={'workflow_id':workflow_id,'operation':operation}))
