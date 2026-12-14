"""Validate generated fact files before publishing them to Compass."""

from __future__ import annotations

import json
import os
from pathlib import Path

import jsonschema

def validate_compass_fact_file(path: Path, data: dict | None = None) -> dict:
    """Return a parsed fact document after validating it against the schema.

    Args:
        path: Path to the fact file (used for reading if data is None)
        data: Pre-loaded fact data to validate. If None, reads from path.

    Returns:
        The validated fact data.
    """
    if data is None:
        data = json.loads(path.read_text())
    schema_path = Path(os.environ.get("FACT_SCHEMA_PATH", "/opt/schemas/compass_fact_schema.json"))
    schema = json.loads(schema_path.read_text())
    jsonschema.validate(data, schema)
    return data
