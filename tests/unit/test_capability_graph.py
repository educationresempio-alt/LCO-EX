import json
from pathlib import Path

import pytest

from lco.providers import CapabilityDiscovery, CapabilityGraph, CapabilityGraphError, CapabilityNode, CapabilityNodeType, graph_from_report


def test_graph_is_deterministic_and_persistable(tmp_path: Path):
    graph = CapabilityGraph()
    graph.add_node(CapabilityNode("provider:qwen", CapabilityNodeType.PROVIDER, "qwen"))
    graph.add_node(CapabilityNode("model:qwen", CapabilityNodeType.MODEL, "qwen"))
    from lco.providers.capability_graph import CapabilityEdge, CapabilityEdgeType
    graph.add_edge(CapabilityEdge("provider:qwen", "model:qwen", CapabilityEdgeType.PROVIDES))
    target = graph.save(tmp_path / "graph.json")
    assert json.loads(target.read_text())["schema_version"] == "lco.capability-graph.v1"
    assert graph.as_dict() == graph.as_dict()


def test_graph_rejects_duplicates_and_dangling():
    graph = CapabilityGraph()
    node = CapabilityNode("x", CapabilityNodeType.TOOL, "x")
    graph.add_node(node)
    with pytest.raises(CapabilityGraphError):
        graph.add_node(node)
    from lco.providers.capability_graph import CapabilityEdge, CapabilityEdgeType
    with pytest.raises(CapabilityGraphError):
        graph.add_edge(CapabilityEdge("x", "missing", CapabilityEdgeType.PROVIDES))


def test_discovery_report_maps_to_graph():
    report = CapabilityDiscovery("http://127.0.0.1:1").discover()
    graph = graph_from_report(report)
    assert "hardware:local" in graph.nodes
