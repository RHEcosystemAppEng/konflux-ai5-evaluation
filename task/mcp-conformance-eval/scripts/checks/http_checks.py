"""Check HTTP transport, rate limiting, and API contracts."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.request import parse_http_list

from jsonschema import Draft202012Validator

from ..mcp_client import MCPClient, MCPConnectionError, ProbeDeadlineExceeded, RpcResponse, http_origin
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


@dataclass(frozen=True)
class OAuthProbeConfig:
    """Deployment settings for the OAuth resource-server check."""

    resource_url: str | None = None
    expected_issuer: str | None = None
    metadata_origin: str | None = None


OAUTH_RESOURCE_SERVER_CHECK = "oauth-resource-server"
_AUTH_PARAM = re.compile(r"([^\s=]+)\s*=\s*(.*)")
_STRING_ARRAY = {"type": "array", "items": {"type": "string"}}
_OAUTH_METADATA_VALIDATOR = Draft202012Validator({
    "properties": {
        "jwks_uri": {"type": "string"},
        "scopes_supported": _STRING_ARRAY,
        "bearer_methods_supported": {"type": "array", "items": {"enum": ["header", "body", "query"]}},
        "resource_signing_alg_values_supported": {
            "type": "array", "items": {"type": "string", "not": {"const": "none"}},
        },
        "authorization_details_types_supported": _STRING_ARRAY,
        "dpop_signing_alg_values_supported": _STRING_ARRAY,
        "tls_client_certificate_bound_access_tokens": {"type": "boolean"},
        "dpop_bound_access_tokens_required": {"type": "boolean"},
        "signed_metadata": {"type": "string"},
    },
    "patternProperties": {r"^resource_(name|documentation|policy_uri|tos_uri)(#[^#]+)?$": {"type": "string"}},
})


def _oauth_metadata_urls(header: str) -> set[str]:
    """Return metadata URLs advertised in Bearer or DPoP challenges."""
    active = False
    urls = set()
    for item in parse_http_list(header):
        if not item:
            continue
        param = _AUTH_PARAM.fullmatch(item)
        if param is None:
            scheme, *parameters = item.split(maxsplit=1)
            active = scheme.lower() in {"bearer", "dpop"}
            param = _AUTH_PARAM.fullmatch(parameters[0]) if parameters else None
        if active and param and param[1].lower() == "resource_metadata":
            quoted_url = re.fullmatch(r'"([^"]+)"', param[2])
            urls.add(quoted_url[1] if quoted_url else "")
    return urls


def _oauth_failure(reason: str, rule: str) -> CheckOutcome:
    return CheckOutcome(
        OAUTH_RESOURCE_SERVER_CHECK, STATUS_FAIL, reason, findings=[make_finding(severity="high", message=reason, rule_id=rule)]
    )


def check_oauth_resource_server(
    config: OAuthProbeConfig | None,
    *,
    timeout: float,
    probe_deadline: float | None,
) -> CheckOutcome:
    """Verify the unauthenticated OAuth challenge and protected resource metadata."""
    if not config or not config.resource_url:
        return CheckOutcome(OAUTH_RESOURCE_SERVER_CHECK, STATUS_NOT_EVALUATED, "No HTTPS OAuth resource endpoint was configured.")

    resource_url = config.resource_url
    expected_issuer = config.expected_issuer
    metadata_origin = config.metadata_origin
    resource_origin = http_origin(resource_url, require_https=True)
    extra_origin = http_origin(metadata_origin, require_https=True) if metadata_origin else None
    if (
        not resource_origin
        or (metadata_origin and not extra_origin)
        or (expected_issuer and not _valid_oauth_issuer(expected_issuer))
    ):
        return CheckOutcome(
            OAUTH_RESOURCE_SERVER_CHECK, STATUS_NOT_EVALUATED, "OAuth probe configuration contains an invalid HTTPS URL."
        )

    try:
        with MCPClient(resource_url, timeout=timeout, probe_deadline=probe_deadline) as client:
            response = client.initialize(read_body=False)
            if response.status_code == 429 or response.status_code >= 500:
                return CheckOutcome(
                    OAUTH_RESOURCE_SERVER_CHECK, STATUS_NOT_EVALUATED, f"MCP endpoint returned HTTP {response.status_code}."
                )
            if response.status_code != 401:
                return _oauth_failure(
                    f"Unauthenticated initialize returned HTTP {response.status_code}, expected 401.", "oauth-401"
                )

            header = next(
                (value for name, value in response.headers.items() if name.lower() == "www-authenticate"), ""
            )
            urls = _oauth_metadata_urls(header)
            if len(urls) != 1:
                return _oauth_failure(
                    "Expected a Bearer or DPoP challenge advertising one resource_metadata URL.", "oauth-challenge"
                )

            metadata_url = urls.pop()
            origin = http_origin(metadata_url, require_https=True)
            if not origin:
                return _oauth_failure(
                    "The challenge advertised an invalid protected resource metadata URL.", "oauth-metadata-url"
                )
            if origin not in (resource_origin, extra_origin):
                return CheckOutcome(
                    OAUTH_RESOURCE_SERVER_CHECK,
                    STATUS_NOT_EVALUATED,
                    "The metadata URL uses an unconfigured HTTPS origin.",
                )

            status, content_type, body = client.get(metadata_url, follow_redirects=False)
            if status == 429 or status >= 500 or 300 <= status < 400:
                return CheckOutcome(
                    OAUTH_RESOURCE_SERVER_CHECK, STATUS_NOT_EVALUATED, f"Metadata request returned HTTP {status}."
                )
            if status != 200:
                return _oauth_failure(f"Metadata request returned HTTP {status}, expected 200.", "oauth-metadata-status")
            return _validate_oauth_metadata(content_type, body, resource_url, expected_issuer)
    except MCPConnectionError:
        return CheckOutcome(
            OAUTH_RESOURCE_SERVER_CHECK, STATUS_NOT_EVALUATED, "The probe could not reach the resource or metadata endpoint."
        )


def _valid_oauth_issuer(url: object) -> bool:
    return isinstance(url, str) and http_origin(url, require_https=True) is not None and "?" not in url


def _validate_oauth_metadata(content_type: str, body: str, resource: str, issuer: str | None) -> CheckOutcome:
    try:
        metadata = json.loads(body)
    except ValueError:
        metadata = None
    if content_type.split(";", 1)[0].strip().lower() != "application/json" or not isinstance(metadata, dict):
        return _oauth_failure("Protected resource metadata must be an application/json object.", "oauth-metadata-json")

    error = next(_OAUTH_METADATA_VALIDATOR.iter_errors(metadata), None)
    if error is not None:
        return _oauth_failure(f"Metadata field '{error.path[0]}' has an invalid value.", "oauth-metadata-schema")
    if "jwks_uri" in metadata and http_origin(metadata["jwks_uri"], require_https=True) is None:
        return _oauth_failure("Metadata field 'jwks_uri' must be an HTTPS URL.", "oauth-metadata-schema")

    signed_metadata = metadata.get("signed_metadata")
    if isinstance(signed_metadata, str) and signed_metadata and (
        "resource" not in metadata or "authorization_servers" not in metadata
    ):
        return CheckOutcome(
            OAUTH_RESOURCE_SERVER_CHECK,
            STATUS_NOT_EVALUATED,
            "Signed metadata is present and the JSON omits a resource or issuer claim.",
        )
    if metadata.get("resource") != resource:
        return _oauth_failure("Metadata resource does not match the probed HTTPS endpoint.", "oauth-resource-match")
    servers = metadata.get("authorization_servers")
    if not isinstance(servers, list) or not servers or not all(map(_valid_oauth_issuer, servers)):
        return _oauth_failure(
            "Metadata must advertise at least one valid HTTPS authorization server issuer.", "oauth-issuers"
        )
    if not issuer:
        return CheckOutcome(
            OAUTH_RESOURCE_SERVER_CHECK,
            STATUS_NOT_EVALUATED,
            "The challenge and metadata are valid. Configure an expected test issuer to verify issuer selection.",
        )
    if issuer not in servers:
        return _oauth_failure("Metadata does not advertise the configured test issuer.", "oauth-configured-issuer")
    return CheckOutcome(
        OAUTH_RESOURCE_SERVER_CHECK,
        STATUS_PASS,
        "The server challenged unauthenticated requests and advertised valid metadata with the configured issuer.",
    )
