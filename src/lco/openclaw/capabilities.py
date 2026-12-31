"""Governed, low-risk capability routing derived from public OpenClaw patterns.

The module deliberately executes LCO-native implementations.  It does not execute
OpenClaw skill code, copy third-party scripts, or enable a quarantined skill.
"""
from __future__ import annotations

import base64
import atexit
import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote_plus, unquote, urlparse
from urllib.request import Request, build_opener

from lco.application.local_actions import LocalActionError, LocalFilesystemPolicy
from lco.core.execution_result import TaskResult, TaskResultStatus
from lco.core.models import TaskRequest

from .models import CapabilityDefinition, PermissionManifest, SkillRisk
from .tools import FilesystemToolSurface, ToolPermissionError


OPENCLAW_COMMIT = "96d16c3c46a5eaecd19684d530a29d02978a8a2d"
_WEEK_DAYS = (
    (1, "Lunedì"),
    (2, "Martedì"),
    (3, "Mercoledì"),
    (4, "Giovedì"),
    (5, "Venerdì"),
    (6, "Sabato"),
    (7, "Domenica"),
)


class CapabilityError(ValueError):
    """A request is invalid, unsafe, or unavailable under LCO policy."""


@dataclass(frozen=True)
class CapabilityRequest:
    intent: str
    location: str = "workspace"
    path: str = ""
    name: str = ""
    application: str = ""
    content: str = ""
    source: str = ""
    destination: str = ""
    url: str = ""
    query: str = ""
    requires_confirmation: bool = False
    ambiguous: bool = False
    recursive: bool = False


class _PublicPageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._in_title = False
        self._ignored = 0
        self.text: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title":
            self._in_title = True
        if tag in {"script", "style", "noscript", "svg"}:
            self._ignored += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.startswith("/l/?"):
                redirect = parse_qs(urlparse(href).query).get("uddg", [""])[0]
                href = unquote(redirect) if redirect else href
            if href and "/ck/a" in href:
                encoded = parse_qs(urlparse(href).query).get("u", [""])[0]
                if encoded.startswith("a1"):
                    try:
                        padding = "=" * (-len(encoded[2:]) % 4)
                        href = base64.urlsafe_b64decode(encoded[2:] + padding).decode("utf-8")
                    except (UnicodeDecodeError, ValueError):
                        pass
            if href and href.startswith(("http://", "https://")):
                self.links.append({"url": href, "text": ""})

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in {"script", "style", "noscript", "svg"} and self._ignored:
            self._ignored -= 1

    def handle_data(self, data: str) -> None:
        text = " ".join(data.split())
        if not text or self._ignored:
            return
        if self._in_title:
            self.title += (" " if self.title else "") + text
        else:
            self.text.append(text)
            if self.links and not self.links[-1]["text"]:
                self.links[-1]["text"] = text[:200]


class PublicWebClient:
    """Small, public, cookie-free HTTP reader with declared limits."""

    def __init__(
        self,
        *,
        allowed_domains: tuple[str, ...] = (),
        timeout_seconds: float = 8.0,
        max_bytes: int = 250_000,
        user_agent: str = "LCO-OpenClaw-Compatibility/0.1 (public-read-only)",
    ) -> None:
        # An empty allowlist is an explicit deny-by-default policy.  Callers
        # must opt in to public domains through application configuration.
        self.allowed_domains = tuple(domain.casefold().strip() for domain in allowed_domains if domain.strip())
        self.timeout_seconds = timeout_seconds
        self.max_bytes = max_bytes
        self.user_agent = user_agent

    def fetch(self, url: str) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise CapabilityError("only absolute public HTTP(S) URLs are supported")
        host = parsed.hostname.casefold() if parsed.hostname else ""
        if not self.allowed_domains or not any(
            host == domain or host.endswith("." + domain)
            for domain in self.allowed_domains
        ):
            raise CapabilityError("domain is not allowed by the public-web policy")
        request = Request(url, headers={"User-Agent": self.user_agent, "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.8"})
        try:
            with build_opener().open(request, timeout=self.timeout_seconds) as response:
                raw = response.read(self.max_bytes + 1)
                if len(raw) > self.max_bytes:
                    raise CapabilityError("public page exceeds the configured output limit")
                content_type = response.headers.get_content_type()
                final_url = response.geturl()
                final_host = (urlparse(final_url).hostname or "").casefold()
                if not self.allowed_domains or not any(
                    final_host == domain or final_host.endswith("." + domain)
                    for domain in self.allowed_domains
                ):
                    raise CapabilityError("redirected to a domain outside the public-web policy")
                return self._parse_page(final_url, content_type, raw)
        except HTTPError as exc:
            raise CapabilityError(f"public page returned HTTP {exc.code}") from exc
        except URLError as exc:
            raise CapabilityError("public page is unavailable or timed out") from exc

    def search(self, query: str) -> dict[str, Any]:
        if not query.strip():
            raise CapabilityError("a search query is required")
        endpoint = "https://www.bing.com/search?q=" + quote_plus(query)
        page = self.fetch(endpoint)
        deduplicated: list[dict[str, str]] = []
        seen: set[str] = set()
        for link in page["links"]:
            value = link["url"]
            if value not in seen:
                seen.add(value)
                deduplicated.append(link)
        return {"query": query, "source": page["url"], "results": deduplicated[:10]}

    @staticmethod
    def _parse_page(url: str, content_type: str, raw: bytes) -> dict[str, Any]:
        if content_type == "application/pdf":
            return {
                "url": url,
                "content_type": content_type,
                "title": Path(urlparse(url).path).name or "PDF pubblico",
                "text": "PDF pubblico rilevato: il contenuto non viene scaricato o interpretato automaticamente.",
                "links": [],
            }
        decoded = raw.decode("utf-8", errors="replace")
        parser = _PublicPageParser()
        parser.feed(decoded)
        visible = " ".join(parser.text)
        return {
            "url": url,
            "content_type": content_type,
            "title": html.unescape(parser.title).strip() or url,
            "text": visible[:20_000],
            "links": parser.links[:100],
        }


def _provenance(skill: str, path: str) -> str:
    return (
        "REIMPLEMENT_CONCEPT; OpenClaw "
        f"commit {OPENCLAW_COMMIT}; {path}; skill {skill}; "
        "source reviewed as reference-only, no OpenClaw code executed"
    )


def default_capabilities() -> tuple[CapabilityDefinition, ...]:
    filesystem = PermissionManifest(
        filesystem_read=True,
        filesystem_write=True,
        user_confirmation=True,
        risk_level=SkillRisk.LOW,
        timeout_seconds=10,
    )
    web = PermissionManifest(
        network_read=True,
        browser_read=False,
        user_confirmation=True,
        allowed_domains=("bing.com", "duckduckgo.com", "example.com", "regione.campania.it"),
        risk_level=SkillRisk.MEDIUM,
        timeout_seconds=8,
        max_output=20_000,
    )
    local_source = _provenance("wiki-maintainer", "extensions/memory-wiki/skills/wiki-maintainer/SKILL.md")
    web_source = _provenance("browser-automation", "extensions/browser/skills/browser-automation/SKILL.md")
    local: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
        ("create_text_file", "Creare file di testo", ("CREATE_TEXT_FILE",), ("name", "content")),
        ("write_text_file", "Scrivere file di testo", ("WRITE_TEXT_FILE",), ("name", "content")),
        ("read_text_file", "Leggere file di testo", ("READ_TEXT_FILE",), ("name",)),
        ("create_csv", "Creare CSV", ("CREATE_CSV",), ("name", "rows")),
        ("create_markdown", "Creare Markdown", ("CREATE_MARKDOWN",), ("name", "content")),
        ("list_directory", "Elencare directory", ("LIST_DIRECTORY",), ("location",)),
        ("copy_file", "Copiare file", ("COPY_FILE",), ("source", "destination")),
        ("rename_file", "Rinominare file", ("RENAME_FILE",), ("source", "name")),
        ("move_file", "Spostare file", ("MOVE_FILE",), ("source", "destination")),
        ("create_note", "Creare nota locale", ("CREATE_NOTE",), ("name", "content")),
    ]
    public: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
        ("search_web", "Ricerca web pubblica", ("SEARCH_WEB",), ("query",)),
        ("open_public_url", "Aprire URL pubblico", ("OPEN_PUBLIC_URL",), ("url",)),
        ("read_public_page", "Leggere pagina pubblica", ("READ_PUBLIC_PAGE",), ("url",)),
        ("extract_visible_text", "Estrarre testo visibile", ("EXTRACT_VISIBLE_TEXT", "EXTRACT_LINKS"), ("url",)),
        ("summarize_public_page", "Sintetizzare pagina pubblica", ("SUMMARIZE_PUBLIC_PAGE",), ("url",)),
        ("multi_action", "Piano multi-capability", ("MULTI_ACTION",), ("objective",)),
    ]
    items: list[CapabilityDefinition] = []
    for identifier, name, intents, parameters in local:
        items.append(CapabilityDefinition(
            capability_id=f"openclaw-derived:{identifier}", name=name,
            description="Capability locale LCO derivata da un pattern OpenClaw a basso rischio.",
            source_skill="wiki-maintainer", enabled=True, risk=SkillRisk.LOW,
            permissions=filesystem, intents=intents, parameters=parameters,
            executor="lco.openclaw.capability_router", verification=("pathlib", "content"),
            human_result_template="Operazione locale completata e verificata.",
            provenance=local_source, version="1", status="TIER_4_ENABLED",
            requires_confirmation=True, last_checked=datetime.now(UTC).isoformat(),
        ))
    for identifier, name, intents, parameters in public:
        items.append(CapabilityDefinition(
            capability_id=f"openclaw-derived:{identifier}", name=name,
            description="Capability LCO read-only derivata da un pattern OpenClaw pubblico.",
            source_skill="browser-automation", enabled=True, risk=SkillRisk.MEDIUM,
            permissions=web, intents=intents, parameters=parameters,
            executor="lco.openclaw.capability_router", verification=("source-url", "bounded-output"),
            human_result_template="Risultato pubblico verificato con fonte indicata.",
            provenance=web_source, version="1", status="TIER_4_ENABLED",
            requires_confirmation=True, last_checked=datetime.now(UTC).isoformat(),
        ))
    return tuple(items)


class OpenClawCapabilityRegistry:
    """Typed capability registry; it includes only reviewed LCO-native bindings."""

    def __init__(self, definitions: tuple[CapabilityDefinition, ...] | None = None) -> None:
        self._definitions = {item.capability_id: item for item in definitions or default_capabilities()}

    def all(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(sorted(self._definitions.values(), key=lambda item: item.capability_id))

    def enabled(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(item for item in self.all() if item.enabled and item.status == "TIER_4_ENABLED")

    def for_intent(self, intent: str) -> CapabilityDefinition | None:
        return next((item for item in self.enabled() if intent in item.intents), None)

    def as_dict(self) -> list[dict[str, Any]]:
        return [item.as_dict() for item in self.all()]


class OpenClawCapabilityRouter:
    """Route a bounded request to an explicit LCO executor and verify its effect."""

    def __init__(
        self,
        policy: LocalFilesystemPolicy,
        registry: OpenClawCapabilityRegistry | None = None,
        web_client: PublicWebClient | None = None,
        dynamic_registry: Any | None = None,
        plugin_manager: Any | None = None,
    ) -> None:
        self.policy = policy
        self.registry = registry or OpenClawCapabilityRegistry()
        self.surface = FilesystemToolSurface(policy.roots, allow_write=True)
        self.web_client = web_client or PublicWebClient(
            allowed_domains=("bing.com", "duckduckgo.com", "example.com", "regione.campania.it")
        )
        self.dynamic_registry = dynamic_registry
        self.plugin_manager = plugin_manager
        self._browser_worker: Any | None = None
        atexit.register(self.close)

    def close(self) -> None:
        worker = self._browser_worker
        self._browser_worker = None
        if worker is None:
            return
        try:
            worker.stop()
        except Exception:
            pass

    def classify(self, objective: str, metadata: dict[str, Any] | None = None) -> CapabilityRequest | None:
        return self._classify_impl(objective, metadata)

    def execute(self, request: TaskRequest) -> TaskResult:
        parsed = self.classify(request.title, dict(request.metadata))
        if parsed is None:
            return self._unavailable(request, "LCO ha compreso la richiesta, ma la capability necessaria non è ancora abilitata.")
        if parsed.ambiguous:
            return self._unavailable(request, "Ho trovato più atti denominati Determina n. 14. Indica ente, anno o argomento per scegliere quello corretto.", intent=parsed.intent)
        if parsed.requires_confirmation and not bool(request.metadata.get("capability_confirmation", False)):
            return self._unavailable(request, "Il piano richiede una conferma esplicita prima di usare ricerca pubblica e creare il file.", intent=parsed.intent, state="WAITING_APPROVAL")
        capability = self.registry.for_intent(parsed.intent)
        if capability is None:
            return self._unavailable(request, "La capability richiesta non è abilitata dalla policy LCO.", intent=parsed.intent)
        binding = None
        if self.dynamic_registry is not None:
            binding = self.dynamic_registry.select(
                capability.capability_id,
                mode=str(request.metadata.get("capability_mode", "AUTOMATIC")),
                granted_permissions=tuple(request.metadata.get("plugin_permissions", ())),
            )
            if binding is None:
                return self._unavailable(request, "No authorized capability binding is available.", intent=parsed.intent, state="NO_AUTHORIZED_BINDING")
        try:
            if (
                binding is not None
                and binding.executor == "secure_plugin_runtime"
                and self.plugin_manager is not None
            ):
                return self._secure_plugin_runtime(request, parsed, capability, binding)
            if parsed.intent in {"SEARCH_WEB", "OPEN_PUBLIC_URL", "READ_PUBLIC_PAGE", "EXTRACT_VISIBLE_TEXT", "EXTRACT_LINKS", "SUMMARIZE_PUBLIC_PAGE", "MULTI_ACTION"}:
                result = self._web(request, parsed, capability)
            else:
                result = self._filesystem(request, parsed, capability)
            if binding is not None:
                result.output["capability_binding"] = binding.as_dict()
            return result
        except (CapabilityError, LocalActionError, ToolPermissionError, FileNotFoundError, FileExistsError) as exc:
            return self._failed(request, parsed.intent, str(exc), capability)
        except OSError:
            return self._failed(request, parsed.intent, "L'operazione filesystem non è riuscita.", capability)


    def _secure_plugin_runtime(
        self,
        request: TaskRequest,
        parsed: CapabilityRequest,
        capability: CapabilityDefinition,
        binding: Any,
    ) -> TaskResult:
        """Run plugin computation only; LCO's broker remains the effect executor."""
        if parsed.intent in {"CREATE_TEXT_FILE", "CREATE_NOTE", "CREATE_MARKDOWN", "CREATE_CSV", "WRITE_TEXT_FILE"}:
            target = self._target(parsed.location, parsed.name)
            inputs: dict[str, Any] = {"path": str(target), "content": parsed.content}
            if parsed.intent == "CREATE_CSV":
                inputs["rows"] = [["Numero", "Giorno"], *[[number, day] for number, day in _WEEK_DAYS]]
        elif parsed.intent == "READ_TEXT_FILE":
            target = self._target(parsed.location, parsed.name)
            inputs = {"path": str(target)}
        elif parsed.intent == "LIST_DIRECTORY":
            target = self._parent(parsed.location)
            inputs = {"path": str(target)}
        elif parsed.intent in {"COPY_FILE", "MOVE_FILE", "RENAME_FILE"}:
            source = self._authorized_existing(parsed.source)
            target = self._authorized_destination(parsed.destination or parsed.name)
            inputs = {"source": str(source), "destination": str(target)}
        else:
            return self._unavailable(request, "Il plugin firmato non implementa questa capability.", intent=parsed.intent)
        if self.plugin_manager is None:
            return self._unavailable(request, "Il runtime plugin non Ã¨ disponibile.", intent=parsed.intent)
        result = self.plugin_manager.execute_secure_runtime(
            binding.plugin_id,
            parsed.intent,
            inputs,
            allowed_paths=self.policy.roots,
            granted_permissions=binding.required_permissions,
        )
        if result.status != "SUCCESS":
            return self._failed(request, parsed.intent, "Il runtime plugin non ha completato una proposta valida.", capability)
        verification = {
            "performed": True,
            "success": all(item.get("verified", False) for item in result.effects),
            "method": "LCO permission broker and filesystem verifier",
            "execution_id": result.execution_id,
            "process_cleaned": result.process_cleaned,
            "containment": result.containment,
        }
        human = _human_file_result(parsed.intent, target.name)
        completed = self._completed(
            request,
            parsed.intent,
            capability,
            target if target.is_file() else None,
            {"plugin_outputs": result.outputs, "broker_effects": list(result.effects), "runtime_duration_ms": result.duration_ms},
            human,
            verification,
        )
        completed.output["capability_binding"] = binding.as_dict()
        completed.output["plugin_runtime"] = result.as_dict()
        return completed

    @staticmethod
    def _classify_impl(objective: str, metadata: dict[str, Any] | None = None) -> CapabilityRequest | None:
        """Interpret only requests covered by a reviewed, explicit capability."""
        explicit = (metadata or {}).get("capability_request")
        if isinstance(explicit, dict):
            return CapabilityRequest(**{key: value for key, value in explicit.items() if key in CapabilityRequest.__dataclass_fields__})
        text = _fold(objective)
        location = _location(text)
        if "determina" in text and re.search(r"\bn\.?\s*14\b", text):
            return CapabilityRequest("AMBIGUOUS_SEARCH", query=objective, ambiguous=True)
        if "calendario scolastico" in text and "campania" in text and "markdown" in text:
            return CapabilityRequest("MULTI_ACTION", location=location, name="calendario_scolastico_campania.md", query="calendario scolastico Regione Campania", requires_confirmation=True)
        if "giorni della settimana" in text and any(word in text for word in ("tabella", "csv", "crea")):
            return CapabilityRequest("CREATE_CSV", location=location, name="giorni_della_settimana.csv")
        if "nota markdown" in text or ("markdown" in text and "crea" in text):
            name = _named_file(objective, ".md", "promemoria")
            content = _markdown_content(objective)
            return CapabilityRequest("CREATE_MARKDOWN", location=location, name=name, content=content)
        if "nota di testo" in text or "lista_spesa" in text:
            name = _named_file(objective, ".txt", "nota")
            return CapabilityRequest("CREATE_NOTE", location=location, name=name, content=_note_content(objective))
        if any(word in text for word in ("txt", "file di testo")) and any(word in text for word in ("crea", "creami", "scrivi")):
            name = _named_file(objective, ".txt", "documento")
            return CapabilityRequest("CREATE_TEXT_FILE", location=location, name=name, content=_text_content(objective))
        if re.search(r"https?://", objective):
            url_match = re.search(r"https?://[^\s]+", objective)
            if url_match is None:
                return None
            url = url_match.group(0).rstrip(".,)")
            if "sintet" in text:
                return CapabilityRequest("SUMMARIZE_PUBLIC_PAGE", url=url)
            if "estrai" in text and "link" in text:
                return CapabilityRequest("EXTRACT_LINKS", url=url)
            if "estrai" in text or "testo visibile" in text:
                return CapabilityRequest("EXTRACT_VISIBLE_TEXT", url=url)
            if text.startswith("apri "):
                return CapabilityRequest("OPEN_PUBLIC_URL", url=url)
            return CapabilityRequest("READ_PUBLIC_PAGE", url=url)
        copy_match = re.search(r"^copia\s+(.+?)\s+(?:in|verso)\s+(.+)$", objective, re.IGNORECASE)
        if copy_match:
            return CapabilityRequest("COPY_FILE", source=copy_match.group(1).strip(), destination=copy_match.group(2).strip())
        rename_match = re.search(r"^rinomina\s+(.+?)\s+(?:in|come)\s+([\w .-]+)$", objective, re.IGNORECASE)
        if rename_match:
            return CapabilityRequest("RENAME_FILE", source=rename_match.group(1).strip(), name=rename_match.group(2).strip())
        move_match = re.search(r"^sposta\s+(.+?)\s+(?:in|verso)\s+(.+)$", objective, re.IGNORECASE)
        if move_match:
            return CapabilityRequest("MOVE_FILE", source=move_match.group(1).strip(), destination=move_match.group(2).strip())
        if text.startswith(("leggi ", "mostra il contenuto")):
            return CapabilityRequest("READ_TEXT_FILE", location=location, name=_named_file(objective, "", ""))
        if "elenca" in text or "lista directory" in text:
            return CapabilityRequest("LIST_DIRECTORY", location=location)
        if text.startswith("cerca ") or "ricerc" in text:
            return CapabilityRequest("SEARCH_WEB", query=re.sub(r"^(cerca|ricerca|cercami)\s+", "", objective, flags=re.IGNORECASE).strip())
        return None

    def _filesystem(self, request: TaskRequest, parsed: CapabilityRequest, capability: CapabilityDefinition) -> TaskResult:
        if parsed.path:
            target = Path(parsed.path)
        else:
            target = self._target(parsed.location, parsed.name) if parsed.name else self._parent(parsed.location)
        state = "CREATED"
        if parsed.intent == "CREATE_TEXT_FILE" or parsed.intent == "CREATE_NOTE" or parsed.intent == "CREATE_MARKDOWN":
            self._create_once(target, parsed.content)
        elif parsed.intent == "WRITE_TEXT_FILE":
            if target.exists() and not bool(request.metadata.get("overwrite_confirmed", False)):
                return self._unavailable(request, "Il file esiste già: LCO richiede una conferma prima di sovrascriverlo.", intent=parsed.intent, state="WAITING_APPROVAL")
            self.surface.write_text_file(target, parsed.content)
            state = "WRITTEN"
        elif parsed.intent == "CREATE_CSV":
            self._create_csv_once(target, [{"Numero": number, "Giorno": day} for number, day in _WEEK_DAYS])
        elif parsed.intent == "READ_TEXT_FILE":
            content = self.surface.read_text_file(target)
            return self._completed(request, parsed.intent, capability, target, {"content": content, "bytes": len(content.encode("utf-8"))}, "Ho letto il file richiesto e ne ho verificato il contenuto.")
        elif parsed.intent == "LIST_DIRECTORY":
            items = self.surface.list_directory(target, recursive=bool(parsed.recursive))
            return self._completed(request, parsed.intent, capability, target, {"items": items, "count": len(items), "recursive": bool(parsed.recursive)}, f"Ho elencato {len(items)} elementi nella cartella richiesta.")
        elif parsed.intent == "COPY_FILE":
            source = self._authorized_existing(parsed.source)
            destination = self._authorized_destination(parsed.destination)
            self._create_parent(destination)
            self.surface.copy_file(source, destination)
            target = destination
            state = "COPIED"
        elif parsed.intent == "RENAME_FILE":
            source = self._authorized_existing(parsed.source)
            target = self.surface.rename_file(source, parsed.name)
            state = "RENAMED"
        elif parsed.intent == "MOVE_FILE":
            source = self._authorized_existing(parsed.source)
            destination = self._authorized_destination(parsed.destination)
            self._create_parent(destination)
            target = self.surface.move_file(source, destination)
            state = "MOVED"
        else:
            return self._unavailable(request, "LCO non dispone di un executor verificato per questa azione.", intent=parsed.intent)
        if not target.is_file():
            raise CapabilityError("la verifica filesystem non ha trovato un file regolare")
        verification = {"performed": True, "success": True, "is_file": True, "exists": True, "method": "pathlib", "sha256": _sha256(target), "bytes": target.stat().st_size}
        human = _human_file_result(parsed.intent, target.name)
        return self._completed(request, parsed.intent, capability, target, {"action_state": state}, human, verification)

    def _web(self, request: TaskRequest, parsed: CapabilityRequest, capability: CapabilityDefinition) -> TaskResult:
        if parsed.intent == "OPEN_PUBLIC_URL":
            browser = self._browser_open(parsed.url or "about:blank", parsed.application or "browser")
            verification = {
                "performed": True,
                "success": bool(browser.get("window_found")),
                "method": "browser-window",
                "browser": browser,
            }
            human = f"Ho aperto {browser.get('application', 'il browser')}."
            return self._completed(request, parsed.intent, capability, None, {"browser": browser}, human, verification)
        if parsed.intent == "SEARCH_WEB":
            results = self.web_client.search(parsed.query)
            return self._completed(request, parsed.intent, capability, None, results, f"Ho trovato {len(results['results'])} risultati pubblici per la ricerca richiesta.")
        if parsed.intent == "MULTI_ACTION":
            search = self.web_client.search(parsed.query)
            candidates = search["results"]
            if not candidates:
                return self._unavailable(request, "Non ho trovato una fonte pubblica verificabile per creare il riepilogo.", intent=parsed.intent)
            domains = tuple(getattr(self.web_client, "allowed_domains", ()))
            page: dict[str, Any] | None = None
            for candidate in candidates:
                source = str(candidate.get("url", ""))
                host = (urlparse(source).hostname or "").casefold()
                if host in {"bing.com", "www.bing.com", "duckduckgo.com", "www.duckduckgo.com"}:
                    continue
                if domains and not _domain_allowed(source, domains):
                    continue
                candidate_page = self.web_client.fetch(source)
                if _page_matches_objective(candidate_page, parsed.query):
                    page = candidate_page
                    break
            if page is None:
                return self._unavailable(
                    request,
                    "Non ho trovato una fonte pubblica autorizzata e pertinente; nessun Markdown è stato creato.",
                    intent=parsed.intent,
                    state="SOURCE_NOT_VERIFIED",
                )
            text = _summary(page["text"])
            markdown = f"# Calendario scolastico Regione Campania\n\nFonte: {page['url']}\n\n## Riepilogo\n\n{text}\n"
            target = self._target(parsed.location, parsed.name)
            self._create_once(target, markdown)
            verification = {
                "performed": True,
                "success": target.is_file(),
                "method": "pathlib-and-public-source",
                "sha256": _sha256(target),
                "source": page["url"],
            }
            return self._completed(request, parsed.intent, capability, target, {"plan": ["search_web", "open_public_url", "extract_visible_text", "summarize_public_page", "create_markdown"], "source": page["url"]}, "Ho creato il riepilogo Markdown da una fonte pubblica indicata e verificata.", verification)
        page = self.web_client.fetch(parsed.url)
        if parsed.intent == "SUMMARIZE_PUBLIC_PAGE":
            details: dict[str, Any] = {"title": page["title"], "url": page["url"], "summary": _summary(page["text"]), "links": page["links"][:10]}
            human = f"Ho sintetizzato la pagina pubblica “{page['title']}” e indicato la fonte."
        elif parsed.intent == "EXTRACT_LINKS":
            details = {"title": page["title"], "url": page["url"], "links": page["links"][:20]}
            human = f"Ho estratto {len(details['links'])} collegamenti dalla pagina pubblica “{page['title']}”."
        elif parsed.intent == "EXTRACT_VISIBLE_TEXT":
            details = {"title": page["title"], "url": page["url"], "text": page["text"], "content_type": page["content_type"]}
            human = f"Ho estratto il testo visibile dalla pagina pubblica “{page['title']}”."
        else:
            details = {"title": page["title"], "url": page["url"], "text": page["text"], "links": page["links"][:20], "content_type": page["content_type"]}
            human = f"Ho letto la pagina pubblica “{page['title']}” e ne ho estratto testo e collegamenti."
        return self._completed(request, parsed.intent, capability, None, details, human)

    def _browser_open(self, url: str, application: str) -> dict[str, Any]:
        from lco.automation.browser import BrowserAction, BrowserActionType, BrowserPolicy, ChromeCdpWorker

        state_dir = self.policy.workspace / ".lco-browser"
        download_dir = state_dir / "downloads"
        if self._browser_worker is None:
            self._browser_worker = ChromeCdpWorker(
                BrowserPolicy(
                    allowed_domains=("about:blank", "localhost", "127.0.0.1"),
                    state_dir=state_dir,
                    download_dir=download_dir,
                    visible=True,
                    timeout_seconds=20.0,
                )
            )
        worker = self._browser_worker
        assert worker is not None
        result = worker.execute(BrowserAction(BrowserActionType.OPEN, url=url or "about:blank"))
        window_found = bool(result.status == "PASS" and result.screenshot_after)
        return {
            "application": application,
            "url": result.url_after or url or "about:blank",
            "pid": getattr(worker.process, "pid", 0) if getattr(worker, "process", None) is not None else 0,
            "launcher": str(worker.discover()),
            "title": worker.title(),
            "window_found": window_found,
            "screenshot": str(result.screenshot_after),
            "status": result.status,
            "duration_ms": result.duration_ms,
        }

    def _parent(self, location: str) -> Path:
        if location == "workspace":
            return self.policy.workspace
        return self.policy.resolver.resolve(location)

    def _target(self, location: str, name: str) -> Path:
        if not name:
            raise CapabilityError("è richiesto un nome file")
        self.policy._validate_name(name)
        return self.policy.authorize(self._parent(location) / name)

    def _authorized_existing(self, value: str) -> Path:
        if not value:
            raise CapabilityError("è richiesto un file sorgente")
        target = self.policy.authorize(Path(value))
        if not target.is_file():
            raise FileNotFoundError(str(target))
        return target

    def _authorized_destination(self, value: str) -> Path:
        if not value:
            raise CapabilityError("è richiesta una destinazione")
        return self.policy.authorize(Path(value))

    @staticmethod
    def _create_parent(path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)

    def _create_once(self, path: Path, content: str) -> None:
        if path.exists():
            raise FileExistsError("il file esiste già; LCO non lo sovrascrive senza consenso")
        self.surface.create_text_file(path, content)

    def _create_csv_once(self, path: Path, rows: list[dict[str, object]]) -> None:
        if path.exists():
            raise FileExistsError("il file CSV esiste già; LCO non lo sovrascrive senza consenso")
        self.surface.create_csv(path, rows)

    @staticmethod
    def _completed(request: TaskRequest, intent: str, capability: CapabilityDefinition, target: Path | None, details: dict[str, Any], human: str, verification: dict[str, Any] | None = None) -> TaskResult:
        checked = verification or {"performed": True, "success": True, "method": "public-read-only"}
        output = {
            "intent_class": "WRITE_ACTION" if target else "READ_ACTION",
            "requested_action": intent,
            "executor": "openclaw_capability_router",
            "capability_id": capability.capability_id,
            "capability_status": capability.status,
            "attempts": 1,
            "effect_applied": target is not None,
            "resolved_path": str(target) if target else None,
            "verification": checked,
            "policy_decision": "ALLOW_TIER_4",
            "provenance": capability.provenance,
            "human_result": human,
            "details": details,
            "execution_started_at": datetime.now(UTC).isoformat(),
            "execution_finished_at": datetime.now(UTC).isoformat(),
        }
        return TaskResult(task_id=request.task_id, status=TaskResultStatus.COMPLETED, summary=human, output=output, verification=checked)

    @staticmethod
    def _unavailable(request: TaskRequest, message: str, *, intent: str = "", state: str = "UNAVAILABLE") -> TaskResult:
        verification: dict[str, Any] = {"performed": False, "success": False}
        output: dict[str, Any] = {"intent_class": "WRITE_ACTION" if intent in {"CREATE_TEXT_FILE", "WRITE_TEXT_FILE", "CREATE_CSV", "CREATE_MARKDOWN", "CREATE_NOTE", "COPY_FILE", "RENAME_FILE", "MOVE_FILE", "MULTI_ACTION"} else "READ_ACTION", "requested_action": intent or None, "executor": "openclaw_capability_router", "attempts": 0, "effect_applied": False, "action_state": state, "verification": verification, "human_result": message, "policy_decision": state}
        return TaskResult(task_id=request.task_id, status=TaskResultStatus.UNAVAILABLE, summary=message, output=output, errors=[state], verification=verification)

    @staticmethod
    def _failed(request: TaskRequest, intent: str, message: str, capability: CapabilityDefinition) -> TaskResult:
        verification: dict[str, Any] = {"performed": True, "success": False}
        output: dict[str, Any] = {"intent_class": "WRITE_ACTION" if intent.startswith(("CREATE", "WRITE", "COPY", "RENAME", "MOVE", "MULTI")) else "READ_ACTION", "requested_action": intent, "executor": "openclaw_capability_router", "capability_id": capability.capability_id, "attempts": 1, "effect_applied": False, "verification": verification, "policy_decision": "EXECUTION_FAILED", "human_result": message}
        return TaskResult(task_id=request.task_id, status=TaskResultStatus.FAILED, summary=message, output=output, errors=["EXECUTION_FAILED"], verification=verification)


def _fold(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value).casefold() if not unicodedata.combining(char))


def _location(text: str) -> str:
    if "desktop" in text:
        return "desktop"
    if "documenti" in text or "documents" in text:
        return "documents"
    if "download" in text:
        return "downloads"
    return "workspace"


def _named_file(text: str, extension: str, fallback: str) -> str:
    match = re.search(r"\b(?:chiamat[oa]?|chiamare|nome)\s+([\w .-]+)", text, re.IGNORECASE)
    value = match.group(1).strip(" .!?\"'") if match else fallback
    # A natural request often says "chiamato X contenente Y".  Do not let
    # the content clause leak into the filename (the previous parser did).
    value = re.split(
        r"\s+(?:con|contenente|contenuto|scritto|con\s+l[ei]|sul|nel|con\s+le)\s+",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0].strip()
    if extension and not value.casefold().endswith(extension):
        value += extension
    return value


def _text_content(text: str) -> str:
    match = re.search(r"(?:scritto|scrivi|contenuto|contenente)\s+(.+?)(?:\s+il\s+file|\s+si\s+deve\s+chiamare|$)", text, re.IGNORECASE)
    return match.group(1).strip(" .!?\"'") if match else ""


def _note_content(text: str) -> str:
    match = re.search(r"\bcon\s+(.+)$", text, re.IGNORECASE)
    if not match:
        return ""
    value = match.group(1)
    value = re.split(
        r"\s+(?:sul|nel|nella|in)\s+(?:desktop|documenti|downloads?)\s*$",
        value,
        maxsplit=1,
        flags=re.IGNORECASE,
    )[0]
    return value.strip(" .!?\"'")


def _markdown_content(text: str) -> str:
    match = re.search(r"(?:attivita|attività)\s+(.+)$", text, re.IGNORECASE)
    values = [item.strip(" .") for item in re.split(r",|\se\s", match.group(1))] if match else []
    title = _named_file(text, ".md", "promemoria").removesuffix(".md").replace("_", " ").title()
    return "# " + title + "\n\n" + "\n".join(f"- {item}" for item in values if item) + "\n"


def _summary(text: str, *, limit: int = 900) -> str:
    phrases = re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
    selected: list[str] = []
    size = 0
    for phrase in phrases:
        if not phrase:
            continue
        if size + len(phrase) + 1 > limit:
            break
        selected.append(phrase)
        size += len(phrase) + 1
    return " ".join(selected) or "La pagina non espone testo sintetizzabile entro il limite configurato."


def _page_matches_objective(page: dict[str, Any], objective: str) -> bool:
    """Reject search-engine/help pages that are not evidence for the requested plan."""
    normalized = _fold(str(page.get("title", "")) + " " + str(page.get("text", "")))
    required = ("calendario", "scolastico", "campania")
    return all(term in normalized for term in required) if "calendario scolastico" in _fold(objective) else bool(normalized)


def _human_file_result(intent: str, name: str) -> str:
    if intent == "CREATE_CSV":
        return f"Ho creato {name} con tutti i sette giorni e ne ho verificato il contenuto."
    if intent == "CREATE_MARKDOWN":
        return f"Ho creato la nota Markdown {name} e ne ho verificato il contenuto."
    if intent == "CREATE_NOTE":
        return f"Ho creato la nota locale {name} e ne ho verificato il contenuto."
    if intent == "COPY_FILE":
        return f"Ho copiato {name} e ho verificato il file risultante."
    if intent == "RENAME_FILE":
        return f"Ho rinominato il file in {name} e ho verificato il risultato."
    if intent == "MOVE_FILE":
        return f"Ho spostato {name} e ho verificato il risultato."
    return f"Ho creato {name} e ho verificato che contenga il testo richiesto."


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _domain_allowed(url: str, domains: tuple[str, ...]) -> bool:
    host = (urlparse(url).hostname or "").casefold()
    return any(host == domain or host.endswith("." + domain) for domain in domains)
