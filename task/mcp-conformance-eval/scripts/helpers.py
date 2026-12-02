"""Build findings and write result files for the conformance probe."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .types import CheckOutcome

logger = logging.getLogger(__name__)


def make_finding(*, severity: str, message: str, rule_id: str) -> dict[str, Any]:
    """Build a finding for a server response."""
    return {"severity": severity, "message": message, "rule_id": rule_id, "file_path": None}


def result_filename(check: str) -> str:
    """Filename a check's result is written to (and read back by its gate)."""
    return f"{check}-check.json"


def write_check_result(reports_dir: Path, outcome: CheckOutcome) -> Path:
    """Write one check outcome to ``<reports_dir>/<check>-check.json``."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / result_filename(outcome.check)
    path.write_text(json.dumps(outcome.to_dict(), indent=2))
    logger.info("Wrote %s check result (%s) to %s", outcome.check, outcome.status, path)
    return path
