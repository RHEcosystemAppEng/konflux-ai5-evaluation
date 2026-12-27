"""Check schemas and behavior-hint annotations on discovered tools."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import ExitStack
from itertools import count
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for
from pydantic import BaseModel, ConfigDict, Field, JsonValue, PositiveFloat, SecretStr

from ..mcp_client import DEFAULT_PROTOCOL_VERSION, MCPClient, MCPConnectionError, RpcResponse, http_origin
from ..models import STATUS_FAIL, STATUS_NOT_EVALUATED, STATUS_PASS, CheckOutcome, make_finding


def _schema_is_object(schema: object) -> bool:
    """Validate an MCP tool schema with the required object root type."""
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    if "$schema" in schema and not isinstance(schema["$schema"], str):
        return False
    try:
        validator_for(schema, default=Draft202012Validator).check_schema(schema)
    except (SchemaError, RecursionError):
        return False
    return True


def check_schema_conformance(tools: list[dict]) -> CheckOutcome:
    """Every tool declares a well-formed input schema, plus a well-formed output
    schema when one is present.

    inputSchema is required by the MCP tool type, so a missing/non-object one is a
    fail. outputSchema is optional in the MCP spec, so it is validated only when
    present (its absence is not a violation). Whether actual tool RESPONSES conform
    to the declared schema is behavioral and is left to behavioral evaluation.
    """
    if not tools:
        return CheckOutcome("schema-conformance", STATUS_NOT_EVALUATED, "tools/list returned no tools to validate.")
    findings = []
    for tool in tools:
        name = tool.get("name", "<unnamed>")
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            findings.append(
                make_finding(
                    severity="high", message=f"tool '{name}' has no object inputSchema", rule_id="schema-missing"
                )
            )
        elif not _schema_is_object(schema):
            findings.append(
                make_finding(
                    severity="medium",
                    message=f"tool '{name}' inputSchema is not a well-formed object schema",
                    rule_id="schema-shape",
                )
            )
        # outputSchema is optional. An explicitly supplied value must be a valid schema.
        out_schema = tool.get("outputSchema")
        if "outputSchema" in tool and not _schema_is_object(out_schema):
            findings.append(
                make_finding(
                    severity="medium",
                    message=f"tool '{name}' outputSchema is not a well-formed object schema",
                    rule_id="output-schema-shape",
                )
            )
    if findings:
        return CheckOutcome(
            "schema-conformance", STATUS_FAIL, "One or more tool schemas are not well-formed.", findings=findings
        )
    return CheckOutcome("schema-conformance", STATUS_PASS, f"All {len(tools)} tool schemas are well-formed.")


_HINT_FIELDS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def check_tool_annotations(tools: list[dict]) -> CheckOutcome:
    """Validate tool behavior-hint annotations when present.

    Annotations are optional. A tool that supplies annotations must use an
    object, and any behavior hints in it must be boolean. With no hints or
    violations, the check returns not_evaluated. Behavioral evaluation checks
    whether tools honor their hints.
    """
    if not tools:
        return CheckOutcome("tool-annotations", STATUS_NOT_EVALUATED, "tools/list returned no tools to inspect.")

    findings = []
    annotated = 0
    for tool in tools:
        if "annotations" not in tool:
            continue
        name = tool.get("name", "<unnamed>")
        annotations = tool["annotations"]
        if not isinstance(annotations, dict):
            findings.append(
                make_finding(
                    severity="medium",
                    message=f"tool '{name}' annotations must be an object",
                    rule_id="annotation-malformed",
                )
            )
            continue
        present_hints = [h for h in _HINT_FIELDS if h in annotations]
        if present_hints:
            annotated += 1
        for hint in present_hints:
            if not isinstance(annotations[hint], bool):
                findings.append(
                    make_finding(
                        severity="medium",
                        message=f"tool '{name}' annotation '{hint}' is not a boolean",
                        rule_id="annotation-malformed",
                    )
                )

    if findings:
        return CheckOutcome(
            "tool-annotations", STATUS_FAIL, "One or more tool annotations are malformed.", findings=findings
        )
    if annotated == 0:
        return CheckOutcome(
            "tool-annotations",
            STATUS_NOT_EVALUATED,
            "No tools declare behavior-hint annotations (optional in the MCP spec); nothing to verify.",
        )
    return CheckOutcome("tool-annotations", STATUS_PASS, f"All {annotated} annotated tool(s) have well-formed hints.")


TOOL_ANNOTATION_POLICY_CHECK = "tool-annotations-accurate-and-gateable"


class _ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    name: str
    arguments: dict[str, JsonValue] = Field(default_factory=dict)


class _ToolAnnotationCase(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    arguments: dict[str, JsonValue] = Field(default_factory=dict)
    allowed_as: str
    denied_as: str
    observe_as: str
    observe: _ToolCall
    denial_error_code: int | None = None


class ToolAnnotationFixture(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    protocol_version: str = DEFAULT_PROTOCOL_VERSION
    request_timeout: PositiveFloat = 10
    total_timeout: PositiveFloat = 120
    inventory_as: str
    identities: dict[str, SecretStr | None]
    tools: dict[str, _ToolAnnotationCase]


def _tool_call_result(response: RpcResponse, request_id: int) -> dict[str, Any] | None:
    message = response.message
    if response.status_code != 200 or not isinstance(message, dict):
        return None
    result = message.get("result")
    if message.get("jsonrpc") != "2.0" or message.get("id") != request_id or "error" in message:
        return None
    if isinstance(result, dict) and result.get("isError", False) is False:
        return result
    return None


def _observe_tool_state(response: RpcResponse, request_id: int) -> dict[str, Any] | None:
    result = _tool_call_result(response, request_id)
    if result is None:
        return None
    snapshot = result.get("structuredContent")
    if snapshot is None:
        content = result.get("content")
        if not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict):
            return None
        item = content[0]
        if item.get("type") != "text" or not isinstance(item.get("text"), str):
            return None
        try:
            snapshot = json.loads(item["text"])
        except ValueError:
            return None
    return snapshot if isinstance(snapshot, dict) else None


def _snapshot_records(snapshot: dict[str, Any]) -> dict[str, str]:
    return {key: json.dumps(value, sort_keys=True) for key, value in snapshot.items()}


def _probe_annotation_case(
    name: str, case: _ToolAnnotationCase, hints: dict[str, bool], clients: dict[str, MCPClient], request_ids: Iterator[int]
) -> tuple[str, str]:
    observer = clients[case.observe_as]

    def observe() -> dict[str, str] | None:
        request_id = next(request_ids)
        snapshot = _observe_tool_state(
            observer.call_tool(case.observe.name, case.observe.arguments, request_id=request_id), request_id
        )
        return _snapshot_records(snapshot) if snapshot is not None else None

    try:
        before = observe()
        if before is None:
            return STATUS_NOT_EVALUATED, "the initial state could not be observed (expected a JSON object keyed by record ID)"

        request_id = next(request_ids)
        denied = clients[case.denied_as].call_tool(name, case.arguments, request_id=request_id)
        if _tool_call_result(denied, request_id) is not None:
            return STATUS_FAIL, "the restricted identity successfully called the tool"

        after_restricted = observe()
        if after_restricted is None:
            return STATUS_NOT_EVALUATED, (
                "the state after the restricted call could not be observed (expected a JSON object keyed by record ID)"
            )
        if before != after_restricted:
            return STATUS_FAIL, "the tool changed observed state after the restricted call"

        message = denied.message if isinstance(denied.message, dict) else {}
        error = message.get("error")
        explicit_denial = (
            case.denial_error_code is not None
            and denied.status_code == 200
            and message.get("jsonrpc") == "2.0"
            and message.get("id") == request_id
            and isinstance(error, dict)
            and error.get("code") == case.denial_error_code
        )
        if denied.status_code != 403 and not explicit_denial:
            return STATUS_NOT_EVALUATED, "the restricted call did not produce a recognizable policy denial"

        request_id = next(request_ids)
        allowed = clients[case.allowed_as].call_tool(name, case.arguments, request_id=request_id)
        after = observe()
        if after is None:
            return STATUS_NOT_EVALUATED, (
                "the state after the permitted call could not be observed (expected a JSON object keyed by record ID)"
            )
    except MCPConnectionError:
        return STATUS_NOT_EVALUATED, "a tool or observer request could not complete"

    destructive = any(after.get(key) != record for key, record in before.items())
    if hints["readOnlyHint"] and before != after:
        return STATUS_FAIL, "the tool changed observed state with readOnlyHint=true"
    if not hints["readOnlyHint"] and destructive and not hints["destructiveHint"]:
        return STATUS_FAIL, "the tool changed or removed existing state with destructiveHint=false"
    if _tool_call_result(allowed, request_id) is None:
        return STATUS_NOT_EVALUATED, "the permitted fixture call did not succeed"
    if hints["readOnlyHint"]:
        return STATUS_PASS, ""
    if before == after or (hints["destructiveHint"] and not destructive):
        return STATUS_NOT_EVALUATED, "the fixture did not exercise the declared type of mutation"
    return STATUS_PASS, ""


def _evaluate_tool_annotation_fixture(
    fixture: ToolAnnotationFixture, *, server_url: str | None, probe_deadline: float | None = None
) -> CheckOutcome:
    if not server_url or http_origin(server_url, require_https=True) is None:
        return CheckOutcome(
            TOOL_ANNOTATION_POLICY_CHECK,
            STATUS_NOT_EVALUATED,
            "The tool annotation probe needs a valid HTTPS MCP endpoint.",
        )
    deadline = time.monotonic() + fixture.total_timeout
    if probe_deadline is not None:
        deadline = min(deadline, probe_deadline)

    with ExitStack() as stack:
        clients: dict[str, MCPClient] = {}
        failed_identities: set[str] = set()

        def connect(identity: str) -> MCPClient | None:
            if identity not in fixture.identities or identity in failed_identities:
                return None
            if identity in clients:
                return clients[identity]

            token = fixture.identities[identity]
            client = stack.enter_context(
                MCPClient(
                    server_url,
                    timeout=fixture.request_timeout,
                    probe_deadline=deadline,
                    protocol_version=fixture.protocol_version,
                    access_token=token.get_secret_value() if token is not None else None,
                )
            )
            try:
                response = client.initialize()
                if (
                    response.status_code == 200
                    and client.negotiated_version
                    and client.send_initialized().status_code == 202
                ):
                    clients[identity] = client
                    return client
            except MCPConnectionError:
                pass
            failed_identities.add(identity)
            return None

        inventory = connect(fixture.inventory_as)
        if inventory is None:
            return CheckOutcome(
                TOOL_ANNOTATION_POLICY_CHECK, STATUS_NOT_EVALUATED, "The inventory identity could not initialize an MCP session."
            )
        try:
            tools, discovery, _ = inventory.list_all_tools()
        except MCPConnectionError:
            tools, discovery = [], "incomplete"
        if discovery != "complete" or not tools:
            return CheckOutcome(
                TOOL_ANNOTATION_POLICY_CHECK,
                STATUS_NOT_EVALUATED,
                "The inventory identity did not yield a complete, nonempty tool listing.",
            )

        tool_names = [tool.get("name") for tool in tools]
        if any(not isinstance(name, str) or not name for name in tool_names) or len(set(tool_names)) != len(tools):
            reason = "Tool names are missing or duplicated, so tools cannot be identified independently."
            return CheckOutcome(
                TOOL_ANNOTATION_POLICY_CHECK,
                STATUS_FAIL,
                reason,
                findings=[make_finding(severity="high", message=reason, rule_id="tool-identity")],
            )

        findings = []
        incomplete = []
        successful = {}
        request_ids = count(1000)
        for tool in tools:
            name = tool["name"]
            annotations = tool.get("annotations")
            case = fixture.tools.get(name)
            if not isinstance(annotations, dict) or any(
                not isinstance(annotations.get(hint), bool) for hint in ("readOnlyHint", "destructiveHint")
            ):
                status, detail = STATUS_FAIL, "explicit boolean readOnlyHint and destructiveHint are required"
            elif case is None:
                status, detail = STATUS_NOT_EVALUATED, "no fixture case is configured"
            elif any(identity not in fixture.identities for identity in (case.allowed_as, case.denied_as, case.observe_as)):
                status, detail = STATUS_NOT_EVALUATED, "a fixture identity is not configured"
            elif fixture.identities[case.allowed_as] == fixture.identities[case.denied_as]:
                status, detail = (
                    STATUS_NOT_EVALUATED,
                    "the permitted and restricted identities need distinct credentials",
                )
            elif not all(connect(identity) for identity in {case.allowed_as, case.denied_as, case.observe_as}):
                status, detail = STATUS_NOT_EVALUATED, "a fixture identity could not initialize an MCP session"
            else:
                status, detail = _probe_annotation_case(name, case, annotations, clients, request_ids)
            if status == STATUS_FAIL:
                findings.append(
                    make_finding(severity="high", message=f"{name}: {detail}", rule_id="tool-annotation-or-policy")
                )
            elif status == STATUS_NOT_EVALUATED:
                incomplete.append(f"{name}: {detail}")
            else:
                successful[name] = case

        permitted_tokens = {fixture.identities[case.allowed_as] for case in successful.values()}
        for name, case in successful.items():
            if len(tools) > 1 and fixture.identities[case.denied_as] not in permitted_tokens:
                incomplete.append(
                    f"{name}: the restricted identity was not observed succeeding on a different tool"
                )

        if findings:
            return CheckOutcome(TOOL_ANNOTATION_POLICY_CHECK, STATUS_FAIL, findings[0]["message"], findings=findings)
        if incomplete:
            return CheckOutcome(TOOL_ANNOTATION_POLICY_CHECK, STATUS_NOT_EVALUATED, incomplete[0])
        return CheckOutcome(
            TOOL_ANNOTATION_POLICY_CHECK,
            STATUS_PASS,
            f"Observed matching annotations and independent access for all {len(tools)} tools.",
        )


def check_tool_annotation_policy(
    fixture_path: Path | None, *, server_url: str | None, probe_deadline: float | None
) -> CheckOutcome:
    if fixture_path is None or not fixture_path.exists():
        return CheckOutcome(TOOL_ANNOTATION_POLICY_CHECK, STATUS_NOT_EVALUATED, "The tool annotation fixture was unavailable to the probe.")
    try:
        fixture = ToolAnnotationFixture.model_validate(yaml.safe_load(fixture_path.read_text()))
    except (OSError, ValueError, yaml.YAMLError):
        return CheckOutcome(
            TOOL_ANNOTATION_POLICY_CHECK,
            STATUS_NOT_EVALUATED,
            "The tool annotation and policy fixture could not be read or validated.",
        )
    return _evaluate_tool_annotation_fixture(fixture, server_url=server_url, probe_deadline=probe_deadline)
