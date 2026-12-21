"""Check schemas and behavior-hint annotations on discovered tools."""

from __future__ import annotations

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from jsonschema.validators import validator_for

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
