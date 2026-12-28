"""Check MCP initialization and JSON-RPC error handling."""

from __future__ import annotations

from ..mcp_client import MCPClient, MCPConnectionError, RpcResponse
from ..models import STATUS_FAIL, STATUS_NOT_EVALUATED, STATUS_PASS, CheckOutcome, make_finding


def initialized_notification_accepted(response: RpcResponse | None) -> bool:
    return response is not None and response.status_code == 202 and not response.notification_body_present


def _initialize_findings(msg: dict, result: dict) -> list[dict]:
    findings = []
    if msg.get("jsonrpc") != "2.0":
        findings.append(
            make_finding(
                severity="high",
                message=f"initialize response jsonrpc={msg.get('jsonrpc')!r}, expected '2.0'",
                rule_id="jsonrpc-version",
            )
        )
    if msg.get("id") != 1:
        findings.append(
            make_finding(
                severity="high",
                message=f"initialize response id={msg.get('id')!r} did not echo request id 1",
                rule_id="id-echo",
            )
        )

    for required in ("protocolVersion", "capabilities", "serverInfo"):
        if required not in result:
            message = f"InitializeResult missing '{required}' (capability negotiation)"
        elif required in ("capabilities", "serverInfo") and not isinstance(result[required], dict):
            message = f"InitializeResult field '{required}' must be a JSON object."
        else:
            continue
        findings.append(make_finding(severity="high", message=message, rule_id="init-result"))
    return findings


def _unknown_method_finding(response: RpcResponse) -> dict | None:
    reply = response.message if isinstance(response.message, dict) else {}
    err = reply.get("error")
    if reply.get("jsonrpc") != "2.0" or reply.get("id") != 90:
        return make_finding(
            severity="medium",
            message="unknown-method reply must use JSON-RPC 2.0 and echo request ID 90",
            rule_id="error-unknown-method",
        )
    if not err:
        return make_finding(
            severity="medium",
            message="unknown method did not return a JSON-RPC error object",
            rule_id="error-unknown-method",
        )
    if not isinstance(err, dict):
        # A non-object "error" (e.g. a bare string) is itself a JSON-RPC
        # violation - and calling .get() on it would crash the probe.
        return make_finding(
            severity="medium",
            message=f"unknown method returned a non-object error ({type(err).__name__}): {err!r}",
            rule_id="error-not-object",
        )
    if err.get("code") != -32601:
        return make_finding(
            severity="low",
            message=f"unknown method returned error code {err.get('code')}, expected -32601",
            rule_id="error-code",
        )
    return None


def check_protocol_compliance(
    client: MCPClient, init: RpcResponse, initialized: RpcResponse | None, *, notification_error: str = ""
) -> CheckOutcome:
    """initialize result, capability negotiation, JSON-RPC 2.0 correctness."""
    msg = init.message if isinstance(init.message, dict) else {}
    result = msg.get("result", {}) if isinstance(msg.get("result"), dict) else {}
    findings = _initialize_findings(msg, result)

    if client.negotiated_version is None:
        if "protocolVersion" in result:
            findings.append(
                make_finding(
                    severity="high",
                    message=f"Unsupported protocolVersion {result['protocolVersion']!r}, "
                    f"expected {client.protocol_version!r}",
                    rule_id="protocol-version-negotiation",
                )
            )
        return CheckOutcome("protocol-compliance", STATUS_FAIL, "MCP version negotiation failed.", findings=findings)

    if initialized is None:
        return CheckOutcome(
            "protocol-compliance",
            STATUS_FAIL if findings else STATUS_NOT_EVALUATED,
            notification_error or "MCP initialized notification did not complete.",
            findings=findings,
        )

    if not initialized_notification_accepted(initialized):
        findings.append(
            make_finding(
                severity="high",
                message=f"notifications/initialized returned HTTP {initialized.status_code}, "
                "expected HTTP 202 with an empty body.",
                rule_id="initialized-notification",
            )
        )
        return CheckOutcome(
            "protocol-compliance", STATUS_FAIL, "MCP initialization did not complete.", findings=findings
        )

    # Unknown method must yield a JSON-RPC error (ideally -32601 method not found).
    try:
        unknown = client.post({"jsonrpc": "2.0", "id": 90, "method": "no/such/method", "params": {}})
        finding = _unknown_method_finding(unknown)
        if finding is not None:
            findings.append(finding)

        # Malformed request (bad jsonrpc version) must not be accepted as success.
        bad = client.post({"jsonrpc": "1.0", "id": 91, "method": "tools/list", "params": {}})
        bad_err = bad.message.get("error") if isinstance(bad.message, dict) else None
        if 200 <= bad.status_code < 300 and not bad_err:
            findings.append(
                make_finding(
                    severity="medium",
                    message="malformed request (jsonrpc 1.0) was accepted without an error",
                    rule_id="error-malformed",
                )
            )
    except MCPConnectionError as exc:
        # A mid-probe disconnect must not erase conformance violations already found:
        # if we collected any, report them as a FAIL; only a disconnect with nothing
        # collected yet is genuinely not_evaluated.
        if findings:
            return CheckOutcome(
                "protocol-compliance",
                STATUS_FAIL,
                f"Protocol/JSON-RPC 2.0 conformance violations found before the server became "
                f"unreachable mid-probe: {exc}",
                findings=findings,
            )
        return CheckOutcome("protocol-compliance", STATUS_NOT_EVALUATED, f"Server became unreachable mid-probe: {exc}")

    if findings:
        return CheckOutcome(
            "protocol-compliance", STATUS_FAIL, "Protocol/JSON-RPC 2.0 conformance violations found.", findings=findings
        )
    return CheckOutcome(
        "protocol-compliance",
        STATUS_PASS,
        "initialize, capability negotiation, and JSON-RPC 2.0 error handling conform.",
    )
