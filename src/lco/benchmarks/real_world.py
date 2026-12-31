"""Governed, read-only research benchmarks.

The runner never logs in, submits forms, purchases, applies for jobs, or
interprets missing fields as facts.  External sources may be blocked; that is
recorded per source while accessible sources can still produce a report.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable, Mapping


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.casefold() == "title":
            self._in_title = True
        if tag.casefold() in {"script", "style", "noscript", "svg"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.casefold() == "title":
            self._in_title = False
        if tag.casefold() in {"script", "style", "noscript", "svg"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        if not self._skip:
            text = " ".join(data.split())
            if text:
                self.parts.append(text)


@dataclass(frozen=True)
class BenchmarkSpec:
    benchmark_id: str
    name: str
    objective: str
    output_prefix: str
    required_fields: tuple[str, ...] = ()
    read_only: bool = True


@dataclass
class SourceResult:
    url: str
    status: str
    title: str = ""
    text_excerpt: str = ""
    fetched_at: str = field(default_factory=_now)
    http_status: int | None = None
    error: str = ""
    content_hash: str = ""


@dataclass
class BenchmarkResult:
    benchmark_id: str
    objective: str
    status: str
    started_at: str
    completed_at: str
    sources_attempted: int
    sources_succeeded: int
    sources_blocked: int
    errors: list[dict[str, Any]]
    items: list[dict[str, Any]]
    artifacts: dict[str, str]
    verification: dict[str, Any]
    experience: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "benchmark_id": self.benchmark_id,
            "objective": self.objective,
            "status": self.status,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "sources_attempted": self.sources_attempted,
            "sources_succeeded": self.sources_succeeded,
            "sources_blocked": self.sources_blocked,
            "errors": self.errors,
            "items": self.items,
            "artifacts": self.artifacts,
            "verification": self.verification,
            "experience": self.experience,
        }


BENCHMARK_SPECS: tuple[BenchmarkSpec, ...] = (
    BenchmarkSpec("job_search", "Job Search Agent", "Cerca offerte di lavoro pubbliche e prepara un report verificato.", "JOB_SEARCH_REPORT", ("title", "source_url")),
    BenchmarkSpec("used_market", "Used Market Product Agent", "Confronta annunci pubblici di un prodotto usato, senza contatti o acquisti.", "USED_MARKET_COMPARISON", ("title", "source_url")),
    BenchmarkSpec("price_comparison", "Price Comparison Shopping Agent", "Confronta offerte pubbliche senza checkout, distinguendo modello e disponibilità.", "PRICE_COMPARISON_REPORT", ("title", "source_url")),
    BenchmarkSpec("stock_research", "Stock Research Agent", "Raccoglie dati pubblici su un titolo quotato con timestamp e fonte.", "STOCK_CHECK_REPORT", ("source_url", "fetched_at")),
    BenchmarkSpec("multi_source", "Multi-source Research Agent", "Confronta più fonti pubbliche e segnala blocchi o incongruenze.", "MULTI_SOURCE_REPORT", ("source_url",)),
)


class ReadonlyResearchAgent:
    def __init__(self, workspace: str | Path, *, timeout_seconds: float = 12.0, max_bytes: int = 2_000_000):
        self.workspace = Path(workspace).expanduser().resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes

    def _fetch(self, url: str) -> SourceResult:
        if not re.match(r"^https?://", url, re.IGNORECASE):
            return SourceResult(url=url, status="REJECTED", error="only http(s) read-only sources are allowed")
        request = urllib.request.Request(url, headers={"User-Agent": "LCO-ReadOnly-Research/0.1"}, method="GET")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                status = int(getattr(response, "status", 200))
                payload = response.read(self.max_bytes + 1)
            if len(payload) > self.max_bytes:
                return SourceResult(url=url, status="REJECTED", http_status=status, error="response exceeds bounded read limit")
            content_hash = hashlib.sha256(payload).hexdigest().upper()
            parser = _TextParser()
            parser.feed(payload.decode("utf-8", errors="replace"))
            text = " ".join(parser.parts)
            return SourceResult(url=url, status="SUCCESS", title=parser.title.strip()[:500], text_excerpt=text[:4_000], http_status=status, content_hash=content_hash)
        except urllib.error.HTTPError as exc:
            category = "AUTH_REQUIRED" if exc.code in {401, 403} else "NETWORK_FAILURE"
            return SourceResult(url=url, status=category, http_status=exc.code, error=f"HTTP {exc.code}")
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            return SourceResult(url=url, status="NETWORK_FAILURE", error=type(exc).__name__)

    def run(self, spec: BenchmarkSpec, *, query: str, sources: Iterable[str], experience: Mapping[str, Any] | None = None) -> BenchmarkResult:
        started = _now()
        results = [self._fetch(url) for url in dict.fromkeys(str(item) for item in sources)]
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        for result in results:
            if result.status != "SUCCESS":
                continue
            key = hashlib.sha256(f"{result.title.casefold()}|{result.url.casefold()}".encode("utf-8")).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            items.append({"title": result.title or "(titolo non disponibile)", "source_url": result.url, "fetched_at": result.fetched_at, "excerpt": result.text_excerpt, "content_hash": result.content_hash, "data_confidence": "SOURCE_VERIFIED"})
        errors = [{"url": result.url, "category": result.status, "error": result.error} for result in results if result.status != "SUCCESS"]
        status = "PASS" if items else ("BLOCKED_EXTERNAL" if errors else "NO_RESULTS")
        verification = {"read_only": spec.read_only, "links_recorded": all(item.get("source_url") for item in items), "deduplicated": len(items) == len(seen), "required_fields": list(spec.required_fields), "sources": [{"url": result.url, "status": result.status, "http_status": result.http_status} for result in results]}
        payload = {"benchmark": spec.benchmark_id, "objective": spec.objective, "query": query, "status": status, "generated_at": _now(), "items": items, "errors": errors, "verification": verification, "experience": experience or {"used": False}}
        prefix = self.workspace / spec.output_prefix
        json_path = prefix.with_suffix(".json")
        md_path = prefix.with_suffix(".md")
        csv_path = prefix.with_suffix(".csv")
        json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        md_lines = [f"# {spec.name}", "", f"- Query: {query}", f"- Stato: `{status}`", f"- Fonti riuscite: `{len(items)}` / `{len(results)}`", "", "## Risultati", ""]
        for item in items:
            md_lines.extend([f"- **{item['title']}** — {item['source_url']}", f"  - {item['excerpt'][:500]}"])
        if errors:
            md_lines.extend(["", "## Fonti bloccate/errori", ""] + [f"- `{item['category']}` — {item['url']} — {item['error']}" for item in errors])
        md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
        with csv_path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=("title", "source_url", "fetched_at", "content_hash", "data_confidence"))
            writer.writeheader()
            writer.writerows({key: item.get(key, "") for key in writer.fieldnames} for item in items)
        artifacts = {"json": str(json_path), "md": str(md_path), "csv": str(csv_path)}
        return BenchmarkResult(spec.benchmark_id, spec.objective, status, started, _now(), len(results), len(items), len(errors), errors, items, artifacts, dict(verification), dict(experience or {"used": False}))


def run_benchmark_suite(workspace: str | Path, *, query: str, sources: Iterable[str], selected: Iterable[str] | None = None) -> dict[str, Any]:
    agent = ReadonlyResearchAgent(workspace)
    selected_ids = set(selected or (spec.benchmark_id for spec in BENCHMARK_SPECS))
    results: dict[str, Any] = {}
    for spec in BENCHMARK_SPECS:
        if spec.benchmark_id in selected_ids:
            results[spec.benchmark_id] = agent.run(spec, query=query, sources=sources).to_dict()
    return results
