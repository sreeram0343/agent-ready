"""Read-only verification of advertised OpenAPI, AI-plugin and MCP endpoints."""

import json
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel

from agentready.analyzer.fetcher import Fetcher
from agentready.analyzer.parser import Page
from agentready.core.exceptions import AgentReadyError

ProtocolKind = Literal["openapi", "ai_plugin", "mcp"]


class ProtocolCheck(BaseModel, frozen=True):
    """Schema-validated reachability outcome for one advertised agent endpoint."""

    kind: ProtocolKind
    path: str
    reachable: bool
    valid_schema: bool
    status_code: int | None = None
    summary: str


def _validate_protocol_json(kind: ProtocolKind, data: object) -> tuple[bool, str]:
    if not isinstance(data, dict):
        return False, "Response JSON is not an object."
    if kind == "openapi":
        has_version = isinstance(data.get("openapi"), str) or isinstance(
            data.get("swagger"), str
        )
        has_info = isinstance(data.get("info"), dict)
        has_paths = isinstance(data.get("paths"), dict)
        if has_version and has_info and has_paths:
            return True, f"Valid OpenAPI spec ({len(data['paths'])} path(s))."
        return False, "Missing required openapi/swagger, info, or paths fields."
    if kind == "ai_plugin":
        if isinstance(data.get("schema_version"), str) and isinstance(
            data.get("name_for_model"), str
        ):
            return True, "Valid ai-plugin.json manifest."
        return False, "Missing schema_version or name_for_model."
    # MCP discovery manifest
    if any(
        k in data for k in ("name", "servers", "tools", "capabilities", "mcpVersion")
    ):
        return True, "Valid MCP discovery document."
    return False, "JSON object lacks recognizable MCP metadata fields."


def _candidate_endpoints(
    root: str, pages: list[Page]
) -> list[tuple[ProtocolKind, str]]:
    """Collect up to 3 same-origin protocol discovery URLs without duplicates."""
    origin = urlsplit(root)[:2]
    candidates: list[tuple[ProtocolKind, str]] = [
        ("openapi", root + "openapi.json"),
        ("ai_plugin", root + ".well-known/ai-plugin.json"),
        ("mcp", root + ".well-known/mcp.json"),
    ]
    seen = {url for _, url in candidates}
    for page in pages[:10]:
        for link in page.links:
            parts = urlsplit(link.url)
            if parts[:2] != origin or link.url in seen:
                continue
            low = parts.path.lower()
            if low.endswith(("openapi.json", "swagger.json")):
                candidates.insert(0, ("openapi", link.url))
                seen.add(link.url)
            elif "mcp" in low and low.endswith(".json"):
                candidates.insert(0, ("mcp", link.url))
                seen.add(link.url)
    return candidates[:3]


async def verify_protocols(
    root_url: str,
    pages: list[Page],
    fetcher: Fetcher,
    *,
    max_probes: int = 3,
) -> list[ProtocolCheck]:
    """Probe advertised agent-protocol endpoints via the DNS-pinned Fetcher."""
    parts = urlsplit(root_url)
    root = f"{parts.scheme}://{parts.netloc}/"
    origin = parts[:2]

    async def same_origin(url: str) -> bool:
        return urlsplit(url)[:2] == origin

    results: list[ProtocolCheck] = []
    for kind, target in _candidate_endpoints(root, pages)[: max(0, max_probes)]:
        path = urlsplit(target).path or "/"
        try:
            doc = await fetcher.fetch(target, json_doc=True, allowed=same_origin)
        except AgentReadyError as exc:
            status = getattr(exc, "status_code", None)
            results.append(
                ProtocolCheck(
                    kind=kind,
                    path=path,
                    reachable=False,
                    valid_schema=False,
                    status_code=status,
                    summary="Endpoint absent or unreachable.",
                )
            )
            continue
        try:
            payload = json.loads(
                doc.body.decode(doc.charset or "utf-8", errors="replace")
            )
        except (ValueError, UnicodeDecodeError):
            results.append(
                ProtocolCheck(
                    kind=kind,
                    path=path,
                    reachable=True,
                    valid_schema=False,
                    status_code=200,
                    summary="Endpoint reachable but body is not valid JSON.",
                )
            )
            continue
        valid, summary = _validate_protocol_json(kind, payload)
        results.append(
            ProtocolCheck(
                kind=kind,
                path=path,
                reachable=True,
                valid_schema=valid,
                status_code=200,
                summary=summary,
            )
        )
    return results
