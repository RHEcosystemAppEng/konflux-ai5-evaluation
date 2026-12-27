#!/usr/bin/env python3
"""MCP conformance evaluation live probe — CLI entry point.

Connects to a running MCP server over Streamable HTTP and runs the deterministic
(no-LLM) contract/conformance checks, writing one three-state result file per
check for the conformance evaluation gates to read.

Usage:
    python -m mcp_conformance_eval.scripts.probes.conformance_eval_probe --server-url http://<service>:8080/mcp \
        --oauth-resource-url https://<host>/mcp --oauth-expected-issuer https://<issuer> \
        --reports-dir <dir> [--timeout 30] [--openapi-url URL]
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

from ..checks import CONFORMANCE_EVAL_CHECKS
from ..checks.http_checks import (
    OAuthProbeConfig,
    check_http_support,
    check_oauth_resource_server,
    check_openapi_conformance,
    check_rate_limiting,
)
from ..checks.protocol_checks import check_protocol_compliance, initialized_notification_accepted
from ..checks.tool_checks import check_schema_conformance, check_tool_annotation_policy, check_tool_annotations
from ..mcp_client import MCPClient, MCPConnectionError
from ..models import STATUS_FAIL, STATUS_NOT_EVALUATED, CheckOutcome, make_finding, write_check_result

logger = logging.getLogger(__name__)


def _tools_list_failure(check: str, reason: str) -> CheckOutcome:
    return CheckOutcome(
        check,
        STATUS_FAIL,
        reason,
        findings=[make_finding(severity="high", message=reason, rule_id="tools-list-malformed")],
    )


def probe_all(
    server_url: str,
    *,
    timeout: float = 30.0,
    openapi_url: str | None = None,
    probe_deadline: float | None = None,
    oauth: OAuthProbeConfig | None = None,
    tool_check_fixture: Path | None = None,
) -> list[CheckOutcome]:
    """Run conformance checks against the deployed server and the configured HTTPS endpoint.

    If the initial initialize request is unreachable, all checks are reported
    not_evaluated. A later disconnect leaves completed observations intact.
    """
    with MCPClient(server_url, timeout=timeout, probe_deadline=probe_deadline) as client:
        try:
            init = client.initialize()
        except MCPConnectionError as exc:
            reason = f"Server unreachable at {server_url}: {exc}"
            logger.warning(reason)
            return [CheckOutcome(name, STATUS_NOT_EVALUATED, reason) for name in CONFORMANCE_EVAL_CHECKS]

        initialized = None
        notification_error = ""
        if client.negotiated_version is not None:
            try:
                initialized = client.send_initialized()
            except MCPConnectionError as exc:
                notification_error = f"Could not complete notifications/initialized: {exc}"
                logger.warning(notification_error)

        http_outcome = check_http_support(init)
        protocol_outcome = check_protocol_compliance(client, init, initialized, notification_error=notification_error)
        # list_all_tools validates each page before adding tool definitions.
        if initialized_notification_accepted(initialized):
            try:
                tools, discovery_status, reason = client.list_all_tools()
            except MCPConnectionError as exc:
                tools, discovery_status = [], "unavailable"
                reason = f"Could not read the first tools/list page: {exc}"
                logger.warning(reason)
        else:
            tools, discovery_status = [], "unavailable"
            reason = notification_error or "MCP initialization did not complete."

        incomplete_reason = reason if discovery_status in ("incomplete", "unavailable") else ""
        if discovery_status == "error":
            schema_outcome = _tools_list_failure("schema-conformance", reason)
            annotation_outcome = _tools_list_failure("tool-annotations", reason)
        else:
            schema_outcome = check_schema_conformance(tools)
            annotation_outcome = check_tool_annotations(tools)
            if incomplete_reason:
                for outcome in (schema_outcome, annotation_outcome):
                    if outcome.status != STATUS_FAIL:
                        outcome.status = STATUS_NOT_EVALUATED
                        outcome.reason = incomplete_reason

        openapi_outcome = check_openapi_conformance(
            client, tools, openapi_url=openapi_url, incomplete_reason=incomplete_reason
        )
        oauth_outcome = check_oauth_resource_server(oauth, timeout=timeout, probe_deadline=probe_deadline)
        tool_policy_outcome = check_tool_annotation_policy(
            tool_check_fixture, server_url=oauth.resource_url if oauth else None, probe_deadline=probe_deadline
        )

        # Run the burst last so a shared rate limit cannot affect the other probes.
        rate_outcome = (
            CheckOutcome("rate-limiting", STATUS_NOT_EVALUATED, reason)
            if discovery_status == "unavailable"
            else check_rate_limiting(client)
        )
        return [
            http_outcome,
            protocol_outcome,
            schema_outcome,
            annotation_outcome,
            rate_outcome,
            openapi_outcome,
            oauth_outcome,
            tool_policy_outcome,
        ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="MCP conformance evaluation live probe")
    parser.add_argument("--server-url", required=True, help="MCP endpoint URL, e.g. http://<service>:8080/mcp")
    parser.add_argument(
        "--reports-dir", type=Path, required=True, help="Directory to write <check>-check.json files into"
    )
    parser.add_argument("--timeout", type=float, default=30.0, help="Per-request HTTP timeout in seconds")
    parser.add_argument("--oauth-resource-url", required=True)
    parser.add_argument("--oauth-expected-issuer", required=True)
    parser.add_argument("--tool-check-fixture", type=Path)
    parser.add_argument(
        "--openapi-url",
        default=None,
        help="Explicit OpenAPI contract URL. If omitted, well-known paths on the server root are probed.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    start = time.monotonic()
    deadline = os.environ.get("MCP_PROBE_DEADLINE")
    probe_deadline = start + float(deadline) - time.time() if deadline else None
    outcomes = probe_all(
        args.server_url,
        timeout=args.timeout,
        openapi_url=args.openapi_url,
        probe_deadline=probe_deadline,
        tool_check_fixture=args.tool_check_fixture,
        oauth=OAuthProbeConfig(
            resource_url=args.oauth_resource_url,
            expected_issuer=args.oauth_expected_issuer,
        ),
    )
    for outcome in outcomes:
        write_check_result(args.reports_dir, outcome)
    logger.info("Conformance probe complete: %d checks in %.1fs", len(outcomes), time.monotonic() - start)
    return 0


if __name__ == "__main__":
    sys.exit(main())
