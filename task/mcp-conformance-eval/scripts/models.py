"""Check outcomes and result files for MCP conformance evaluation."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

STATUS_PASS = "pass"
STATUS_FAIL = "fail"
STATUS_NOT_EVALUATED = "not_evaluated"
VALID_STATUSES = (STATUS_PASS, STATUS_FAIL, STATUS_NOT_EVALUATED)


@dataclass
class CheckOutcome:
    """Result of a single conformance evaluation check."""

    check: str
    status: str
    reason: str = ""
    source: str = "probe"
    findings: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"invalid status {self.status!r}; expected one of {VALID_STATUSES}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "status": self.status,
            "source": self.source,
            "reason": self.reason,
            "findings": self.findings,
        }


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
