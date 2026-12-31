"""Read-only ClawHub metadata client; no authentication or installation."""
from __future__ import annotations

import json
from dataclasses import dataclass
from urllib.error import URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


class ClawHubError(RuntimeError):
    pass


@dataclass(frozen=True)
class ClawHubClient:
    endpoint: str = "https://clawhub.com"
    timeout_seconds: float = 10.0

    def _get(self, path: str) -> dict[str, object]:
        if not self.endpoint.startswith("https://"):
            raise ClawHubError("ClawHub endpoint must use HTTPS")
        request = Request(self.endpoint.rstrip("/") + path, headers={"Accept": "application/json"})
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (OSError, URLError, json.JSONDecodeError) as exc:
            raise ClawHubError(str(exc)) from exc
        if not isinstance(payload, dict):
            raise ClawHubError("invalid ClawHub response")
        return payload

    def search(self, term: str) -> dict[str, object]:
        if not term.strip() or len(term) > 120:
            raise ValueError("a bounded search term is required")
        return self._get("/api/skills/search?q=" + quote(term.strip()))

    def metadata(self, slug: str) -> dict[str, object]:
        if not slug or "/" not in slug:
            raise ValueError("skill slug must be owner/name")
        return self._get("/api/skills/" + quote(slug, safe="/"))
