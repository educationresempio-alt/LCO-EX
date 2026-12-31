"""Manual, authorized LAN node registry; it never scans the network."""
from __future__ import annotations

import json
import os
import ssl
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.request import Request, urlopen


@dataclass(frozen=True)
class AuthorizedComputeNode:
    node_id: str
    endpoint: str
    public_key_fingerprint: str
    capabilities: tuple[str, ...]
    authorized: bool = False
    revoked: bool = False

    def validate(self) -> "AuthorizedComputeNode":
        if not self.node_id.strip() or not self.endpoint.startswith(("http://", "https://")):
            raise ValueError("invalid authorized node")
        if self.endpoint.startswith("http://") and not any(
            host in self.endpoint for host in ("localhost", "127.0.0.1")
        ):
            raise ValueError("remote nodes require encrypted HTTPS transport")
        if not self.public_key_fingerprint.strip():
            raise ValueError("node fingerprint is required")
        return self


class AuthorizedNodeRegistry:
    def __init__(
        self, path: Path = Path(".lco-state/local-intelligence/authorized-nodes.json")
    ) -> None:
        self.path = path
        self._nodes: dict[str, AuthorizedComputeNode] = {}
        self._load()

    def register(self, node: AuthorizedComputeNode, *, explicit_consent: bool) -> None:
        node.validate()
        if not explicit_consent:
            raise PermissionError("explicit consent is required to authorize a node")
        self._nodes[node.node_id] = AuthorizedComputeNode(
            **{**asdict(node), "authorized": True}
        )
        self._save()

    def revoke(self, node_id: str) -> None:
        node = self._nodes[node_id]
        self._nodes[node_id] = AuthorizedComputeNode(
            **{**asdict(node), "authorized": False, "revoked": True}
        )
        self._save()

    def nodes(self) -> tuple[AuthorizedComputeNode, ...]:
        return tuple(self._nodes[key] for key in sorted(self._nodes))

    def health(self, node_id: str, *, timeout: float = 3.0) -> dict[str, object]:
        node = self._nodes[node_id]
        if not node.authorized or node.revoked:
            return {"available": False, "reason": "node is not authorized"}
        started = time.perf_counter()
        try:
            request = Request(node.endpoint.rstrip("/") + "/health", method="GET")
            context = ssl.create_default_context()
            with urlopen(request, timeout=timeout, context=context) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("invalid health response")
            return {
                "available": True,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "capabilities": list(node.capabilities),
            }
        except (OSError, ValueError, json.JSONDecodeError):
            return {"available": False, "reason": "health check failed"}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "schema_version": "lco.authorized-nodes.v1",
                    "nodes": [
                        {
                            **asdict(node),
                            "capabilities": list(node.capabilities),
                        }
                        for node in self.nodes()
                    ],
                },
                indent=2,
                sort_keys=True,
            ),
            encoding="utf-8",
        )
        os.replace(temporary, self.path)

    def _load(self) -> None:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        for item in payload.get("nodes", ()):
            try:
                node = AuthorizedComputeNode(
                    **{**item, "capabilities": tuple(item.get("capabilities", ()))}
                )
                node.validate()
            except (TypeError, ValueError):
                continue
            self._nodes[node.node_id] = node
