"""JSON Schema validation for phase summaries."""

import json
import os
from pathlib import Path

import jsonschema

def validate_phase_summary(path: Path, data: dict | None = None) -> dict:
    """Return parsed phase summary data after validating against the schema.

    Args:
        path: Path to the summary file (used for reading if data is None).
        data: Pre-loaded summary data to validate. If None, reads from path.

    Returns:
        The validated summary data.
    """
    if data is None:
        data = json.loads(path.read_text())
    schema_path = Path(os.environ.get("REPORT_SCHEMA_PATH", "/opt/schemas/mcp_eval_report_schema.json"))
    schema = json.loads(schema_path.read_text())
    jsonschema.validate(data, schema)
    return data
