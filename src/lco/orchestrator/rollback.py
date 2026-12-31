# RECONSTRUCTED ENGINEERING FILE
# Rebuilt from LCO recovery evidence and verified contracts.
# Classification: RECONSTRUCTED_ENGINEERING_HIGH
# Sources: WU-10 compensating-action contract.
from dataclasses import dataclass
from collections.abc import Callable
@dataclass(frozen=True)
class RollbackResult:
    status:str; completed:int; errors:tuple[str,...]=()
class RollbackManager:
    def rollback(self,actions:list[Callable[[],None]])->RollbackResult:
        completed=0; errors=[]
        for action in reversed(actions):
            try: action(); completed+=1
            except Exception as exc: errors.append(type(exc).__name__)
        return RollbackResult('COMPLETED' if not errors else ('PARTIAL' if completed else 'FAILED'),completed,tuple(errors))
