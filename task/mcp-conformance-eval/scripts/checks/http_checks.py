"""Check HTTP transport, rate limiting, and API contracts."""

from __future__ import annotations

import json
from urllib.parse import urlsplit, urlunsplit

from ..mcp_client import MCPClient, MCPConnectionError, ProbeDeadlineExceeded, RpcResponse
from ..models import STATUS_FAIL, STATUS_NOT_EVALUATED, STATUS_PASS, CheckOutcome, make_finding


def check_http_support(init: RpcResponse) -> CheckOutcome:
    """Server responds correctly over HTTP with a parseable JSON-RPC message."""
    findings = []
    if init.status_code != 200:
        findings.append(
            make_finding(
                severity="high",
                message=f"initialize returned HTTP {init.status_code}, expected 200",
                rule_id="http-status",
            )
        )
    if init.message is None:
        findings.append(
            make_finding(
                severity="high",
                message="initialize response body was not a parseable JSON-RPC message (json or SSE)",
                rule_id="http-body",
            )
        )
    if findings:
        return CheckOutcome(
            "http-support", STATUS_FAIL, "Server did not respond correctly over HTTP.", findings=findings
        )
    return CheckOutcome("http-support", STATUS_PASS, f"Server responded over HTTP (content-type: {init.content_type}).")


def check_rate_limiting(client: MCPClient, *, burst: int = 20) -> CheckOutcome:
    """Send a burst of requests; pass if the server throttles (HTTP 429)."""
    try:
        for i in range(burst):
            if client.list_tools(request_id=1000 + i).status_code == 429:
                return CheckOutcome(
                    "rate-limiting", STATUS_PASS, f"Server returned HTTP 429 on request {i + 1} of the burst."
                )
    except MCPConnectionError as exc:
        return CheckOutcome("rate-limiting", STATUS_NOT_EVALUATED, f"Server unreachable during burst: {exc}")
    return CheckOutcome(
        "rate-limiting",
        STATUS_NOT_EVALUATED,
        f"No throttling observed under a burst of {burst}; cannot tell 'no limit' from a limit above the burst.",
    )


# Well-known locations to probe for an OpenAPI contract, relative to the server root.
_OPENAPI_WELL_KNOWN = (
    "/openapi.json",
    "/openapi.yaml",
    "/openapi",
    "/.well-known/openapi.json",
    "/swagger.json",
)


def _openapi_candidates(endpoint_url: str) -> list[str]:
    """Well-known contract URLs derived from the server root (scheme+host[:port])."""
    parts = urlsplit(endpoint_url)
    base = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    return [base + path for path in _OPENAPI_WELL_KNOWN]


def _parse_openapi(text: str) -> object:
    """Parse a contract body as JSON, then YAML; return None if neither works."""
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        pass
    try:
        import yaml  # baked into the eval image; optional locally

        return yaml.safe_load(text)
    except Exception:
        return None


def _is_openapi3(doc: object) -> bool:
    """Check the OpenAPI 3.x version, required Info fields, and paths object."""
    info = doc.get("info") if isinstance(doc, dict) else None
    return (
        isinstance(doc, dict)
        and isinstance(doc.get("openapi"), str)
        and doc["openapi"].startswith("3.")
        and isinstance(info, dict)
        and isinstance(info.get("title"), str)
        and isinstance(info.get("version"), str)
        and isinstance(doc.get("paths"), dict)
    )


def _probe_rest_contract(client: MCPClient, openapi_url: str | None) -> CheckOutcome | None:
    """Check the explicit REST contract or look under well-known paths."""
    candidates = [openapi_url] if openapi_url else _openapi_candidates(client.endpoint_url)
    for url in candidates:
        try:
            status, _content_type, text = client.get(url)
        except ProbeDeadlineExceeded:
            raise
        except MCPConnectionError:
            continue
        if status != 200 or not text.strip():
            continue
        doc = _parse_openapi(text)
        if doc is None:
            if openapi_url:
                # Explicit URL given by the operator — fail, don't silently skip.
                return CheckOutcome(
                    "openapi-conformance",
                    STATUS_FAIL,
                    f"Contract at {url} did not parse as JSON or YAML.",
                    findings=[
                        make_finding(
                            severity="high",
                            message=f"OpenAPI contract at {url} is not parseable",
                            rule_id="openapi-unparseable",
                        )
                    ],
                )
            # Well-known probe: could be a reverse-proxy health page or unrelated
            # content. Continue to the next candidate.
            continue
        if not _is_openapi3(doc):
            if openapi_url:
                return CheckOutcome(
                    "openapi-conformance",
                    STATUS_FAIL,
                    f"Document at {url} is not a valid OpenAPI 3.x contract.",
                    findings=[
                        make_finding(
                            severity="high",
                            message=f"Document at {url} needs openapi 3.x, info.title, info.version, and paths",
                            rule_id="openapi-invalid",
                        )
                    ],
                )
            continue
        return CheckOutcome(
            "openapi-conformance",
            STATUS_PASS,
            f"Server publishes a valid OpenAPI {doc['openapi']} contract at {url}.",
        )
    return None


def check_openapi_conformance(
    client: MCPClient,
    tools: list[dict],
    *,
    openapi_url: str | None = None,
    incomplete_reason: str = "",
) -> CheckOutcome:
    """Check for a REST contract or an object-valued inputSchema on at least one tool.

    Probe the explicit URL or well-known paths first. A malformed document at
    the explicit URL fails the check. If no REST document qualifies, an
    MCP-native contract can satisfy the check. Without either form of evidence,
    incomplete discovery yields not_evaluated.
    """
    try:
        rest_outcome = _probe_rest_contract(client, openapi_url)
    except ProbeDeadlineExceeded as exc:
        incomplete_reason = str(exc)
    else:
        if rest_outcome is not None:
            return rest_outcome

    if any(isinstance(tool.get("inputSchema"), dict) for tool in tools):
        return CheckOutcome(
            "openapi-conformance",
            STATUS_PASS,
            "No REST OpenAPI contract found. The MCP tools/list response includes at least one object-valued inputSchema.",
        )

    if incomplete_reason:
        return CheckOutcome("openapi-conformance", STATUS_NOT_EVALUATED, incomplete_reason)

    return CheckOutcome(
        "openapi-conformance",
        STATUS_FAIL,
        "No API contract found: no REST OpenAPI document and no MCP-native tools/list with schemas.",
        findings=[
            make_finding(
                severity="high",
                message="No discoverable API contract (REST OpenAPI or MCP-native tools/list with inputSchema)",
                rule_id="openapi-missing",
            )
        ],
    )
