# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: monitoring/health.py.
from enum import StrEnum
from datetime import datetime, timezone
from typing import Any
from .models import LCOModel
class ComponentKind(StrEnum): EXECUTOR='EXECUTOR'; PROVIDER='PROVIDER'; STORE='STORE'; CACHE='CACHE'
class HealthStatus(StrEnum): AVAILABLE='AVAILABLE'; DEGRADED='DEGRADED'; UNAVAILABLE='UNAVAILABLE'
class HealthRecord(LCOModel): component_kind:ComponentKind; component_id:str; status:HealthStatus=HealthStatus.AVAILABLE; latency_ms:float=0; checked_at:datetime=__import__('pydantic').Field(default_factory=lambda:datetime.now(timezone.utc)); metadata:dict[str, Any]=dict()
