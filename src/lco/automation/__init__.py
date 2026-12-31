"""Governed browser and Windows desktop automation."""

from .activity import (
    ComputerActivityBus,
    ComputerActivityEvent,
    ComputerActivityEventType,
    ComputerActivityState,
    ComputerControlSession,
    GLOBAL_COMPUTER_ACTIVITY_BUS,
)

from .browser import (
    BrowserAction,
    BrowserActionResult,
    BrowserActionType,
    BrowserAutomationError,
    BrowserPolicy,
    ChromeCdpWorker,
)
from .desktop import (
    DesktopAction,
    DesktopActionResult,
    DesktopActionType,
    DesktopAutomationError,
    DesktopController,
)
from .input_monitor import PhysicalInputMonitor
from .workflows import (
    AutomationDefinition,
    AutomationRun,
    AutomationRunState,
    AutomationStep,
    AutomationStore,
    DeterministicAutomationExecutor,
)

__all__ = [
    "ComputerActivityBus",
    "ComputerActivityEvent",
    "ComputerActivityEventType",
    "ComputerActivityState",
    "ComputerControlSession",
    "GLOBAL_COMPUTER_ACTIVITY_BUS",
    "BrowserAction",
    "BrowserActionResult",
    "BrowserActionType",
    "BrowserAutomationError",
    "BrowserPolicy",
    "ChromeCdpWorker",
    "DesktopAction",
    "DesktopActionResult",
    "DesktopActionType",
    "DesktopAutomationError",
    "DesktopController",
    "PhysicalInputMonitor",
    "AutomationDefinition",
    "AutomationRun",
    "AutomationRunState",
    "AutomationStep",
    "AutomationStore",
    "DeterministicAutomationExecutor",
]
