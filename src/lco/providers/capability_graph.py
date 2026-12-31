from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class CapabilityNodeType(StrEnum):
    PROVIDER = "provider"
    TOOL = "tool"
    MODEL = "model"
    HARDWARE = "hardware"


class Availability(StrEnum):
    INSTALLED = "installed"
    REACHABLE = "reachable"
    USABLE = "usable"
    UNKNOWN = "unknown"


class CapabilityEdgeType(StrEnum):
    PROVIDES = "provides"
    REQUIRES_CONSENT = "requires_consent"


@dataclass(frozen=True)
class CapabilityProvenance:
    source: str
    confidence: str = "observed"


@dataclass(frozen=True)
class CapabilityNode:
    node_id: str
    node_type: CapabilityNodeType
    name: str
    availability: Availability = Availability.UNKNOWN
    authenticated: bool | None = None
    requires_consent: bool = False
    capabilities: tuple[str, ...] = ()
    provenance: tuple[CapabilityProvenance, ...] = ()


@dataclass(frozen=True)
class CapabilityEdge:
    source: str
    target: str
    edge_type: CapabilityEdgeType


class CapabilityGraphError(ValueError):
    pass


@dataclass
class CapabilityGraph:
    schema_version: str = "lco.capability-graph.v1"
    nodes: dict[str, CapabilityNode] = field(default_factory=dict)
    edges: set[CapabilityEdge] = field(default_factory=set)

    def add_node(self, node: CapabilityNode) -> None:
        if node.node_id in self.nodes:
            raise CapabilityGraphError(f"duplicate node: {node.node_id}")
        self.nodes[node.node_id] = node

    def add_edge(self, edge: CapabilityEdge) -> None:
        if edge.source not in self.nodes or edge.target not in self.nodes:
            raise CapabilityGraphError("dangling capability edge")
        self.edges.add(edge)

    def validate(self) -> "CapabilityGraph":
        for edge in self.edges:
            if edge.source not in self.nodes or edge.target not in self.nodes:
                raise CapabilityGraphError("dangling capability edge")
        return self

    def as_dict(self) -> dict[str, Any]:
        nodes = []
        for node_id in sorted(self.nodes):
            node = self.nodes[node_id]
            nodes.append(asdict(node) | {"node_type": node.node_type.value, "availability": node.availability.value, "provenance": [asdict(p) for p in node.provenance]})
        edges = [asdict(edge) | {"edge_type": edge.edge_type.value} for edge in sorted(self.edges, key=lambda item: (item.source, item.target))]
        return {"schema_version": self.schema_version, "nodes": nodes, "edges": edges}

    def save(self, path: Path) -> Path:
        self.validate()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.as_dict(), indent=2, sort_keys=True), encoding="utf-8")
        return path


def graph_from_report(report: Any, registry: Any | None = None) -> CapabilityGraph:
    graph = CapabilityGraph()
    for tool in report.tools:
        graph.add_node(CapabilityNode(f"tool:{tool.name}", CapabilityNodeType.TOOL, tool.name, Availability.INSTALLED if tool.installed else Availability.UNKNOWN, None, False, tool.modes, (CapabilityProvenance("capability-discovery"),)))
    for provider in report.providers:
        availability = Availability.REACHABLE if provider.available else Availability.UNKNOWN
        provider_id = f"provider:{provider.name}"
        graph.add_node(CapabilityNode(provider_id, CapabilityNodeType.PROVIDER, provider.name, availability, provider.authenticated, provider.name != "ollama", provenance=(CapabilityProvenance("capability-discovery"),)))
        for model in provider.models:
            model_id = f"model:{model}"
            graph.add_node(CapabilityNode(model_id, CapabilityNodeType.MODEL, model, availability, provider.authenticated, provider.name != "ollama", provenance=(CapabilityProvenance("capability-discovery"),)))
            graph.add_edge(CapabilityEdge(provider_id, model_id, CapabilityEdgeType.PROVIDES))
    graph.add_node(CapabilityNode("hardware:local", CapabilityNodeType.HARDWARE, report.hardware.platform, Availability.USABLE, capabilities=(f"cpu:{report.hardware.cpu_count}",), provenance=(CapabilityProvenance("capability-discovery"),)))
    if registry:
        for record in registry.records():
            node_id = f"provider:{record.provider_id}"
            if node_id not in graph.nodes:
                graph.add_node(CapabilityNode(node_id, CapabilityNodeType.PROVIDER, record.provider_id, Availability.REACHABLE if record.available else Availability.UNKNOWN, record.authenticated, record.tier.value.startswith("CLIENT_"), record.capabilities, (CapabilityProvenance("capability-registry"),)))
    return graph.validate()
