"""Autonomous task composition and safe desktop operations."""

from .desktop import DesktopApplication, DesktopApplicationResolver, DesktopLaunch, DesktopResolverError
from .engine import AutonomousPlan, AutonomousTaskEngine, StrategyHandler
from .models import AutonomousEvidence, AutonomousTask, AutonomousTaskStatus, StrategySwitch

__all__ = [
    "AutonomousEvidence",
    "AutonomousPlan",
    "AutonomousTask",
    "AutonomousTaskEngine",
    "AutonomousTaskStatus",
    "DesktopApplication",
    "DesktopApplicationResolver",
    "DesktopLaunch",
    "DesktopResolverError",
    "StrategyHandler",
    "StrategySwitch",
]
