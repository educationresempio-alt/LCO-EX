"""Non-invasive local capability discovery."""
from .discovery import CapabilityDiscovery, CapabilityReport, LocalHardwareProfile, ProviderCapability, ToolCapability
from .capability_graph import CapabilityGraph, CapabilityNode, CapabilityNodeType, CapabilityEdge, CapabilityProvenance, CapabilityGraphError, graph_from_report
from .product import ModelRouter, ProductTaskType, ProviderCatalog, ProviderDescriptor, ProviderKind, ProviderState, RoutingDecision, RoutingMode

__all__ = ["CapabilityDiscovery", "CapabilityReport", "LocalHardwareProfile", "ProviderCapability", "ToolCapability", "CapabilityGraph", "CapabilityNode", "CapabilityNodeType", "CapabilityEdge", "CapabilityProvenance", "CapabilityGraphError", "graph_from_report", "ModelRouter", "ProductTaskType", "ProviderCatalog", "ProviderDescriptor", "ProviderKind", "ProviderState", "RoutingDecision", "RoutingMode"]
