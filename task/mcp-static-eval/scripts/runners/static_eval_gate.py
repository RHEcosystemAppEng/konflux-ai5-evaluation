#!/usr/bin/env python3
"""Run the MCP static evaluation gates over the normalized scan reports.

Reads the three scan JSON files produced by the static evaluation scanners, evaluates
each gate, and writes results:

- ``<gate>-result.json`` per gate (the full GateResult) → results directory
- ``static-eval-summary.json`` (overall pass/fail + per-gate summary) → reports directory

All checks always run and results (pass/fail) are logged. Summary is always created.
The task itself does not fail based on check results.

Usage:
    python -m mcp_static_eval.scripts.runners.static_eval_gate --results-dir <dir> --reports-dir <dir>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from abevalflow.gates.base import GateMode, GateResult
from abevalflow.gates.security.base import SecurityGate
from abevalflow.observability.decorators import timed_gate
from abevalflow.schemas import GatePolicy

from ..scanners import static_eval_license_scan, static_eval_no_user_code_scan, static_eval_secrets_scan

logger = logging.getLogger(__name__)

SUMMARY_FILENAME = "static-eval-summary.json"


class SecretsGate(SecurityGate):
    """Static hardcoded-credential scan gate (gitleaks-backed)."""

    name = "mcp-secrets"
    scan_filename = static_eval_secrets_scan.SCAN_FILENAME

    @timed_gate
    def evaluate(self, reports_dir: Path, policy: GatePolicy) -> GateResult:
        """Evaluate the normalized gitleaks secrets scan."""
        return self.evaluate_scan_json(reports_dir, policy)


class NoUserCodeGate(SecurityGate):
    """Static dynamic-execution pattern scan gate (semgrep-backed)."""

    name = "mcp-no-user-code"
    scan_filename = static_eval_no_user_code_scan.SCAN_FILENAME

    @timed_gate
    def evaluate(self, reports_dir: Path, policy: GatePolicy) -> GateResult:
        """Evaluate the normalized semgrep dynamic-execution scan."""
        return self.evaluate_scan_json(reports_dir, policy)


class LicenseGate(SecurityGate):
    """Top-level declared-license allow-list gate (licensee-backed)."""

    name = "mcp-license"
    scan_filename = static_eval_license_scan.SCAN_FILENAME

    @timed_gate
    def evaluate(self, reports_dir: Path, policy: GatePolicy) -> GateResult:
        """Evaluate the license allow-list scan."""
        return self.evaluate_scan_json(reports_dir, policy)


STATIC_EVAL_GATES = (SecretsGate, NoUserCodeGate, LicenseGate)


def map_gate_results_to_summary(results: list[GateResult]) -> dict:
    """Build the static evaluation summary from the gate results."""
    return {
        "phase": "static-eval",
        "passed": all(result.passed for result in results),
        "checks": [
            {
                "check": result.get_policy_key(),
                "passed": result.passed,
                "score": result.score,
                "findings": len(result.findings),
                "message": result.message,
            }
            for result in results
        ],
    }


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    parser = argparse.ArgumentParser(description="Run MCP static evaluation gates")
    parser.add_argument(
        "--results-dir",
        type=Path,
        required=True,
        help="Directory holding the static evaluation scan JSON files (input)",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        required=True,
        help="Directory for writing the summary JSON file (output)",
    )
    args = parser.parse_args(argv)

    if not args.results_dir.is_dir():
        logger.error("Not a directory: %s", args.results_dir)
        return 1

    args.reports_dir.mkdir(parents=True, exist_ok=True)

    policy = GatePolicy(default_mode=GateMode.BLOCK)
    results = [gate().evaluate(args.results_dir, policy) for gate in STATIC_EVAL_GATES]

    for result in results:
        gate_key = result.get_policy_key()
        (args.results_dir / f"{gate_key}-result.json").write_text(result.model_dump_json(indent=2))
        logger.info(
            "%s: passed=%s score=%.2f findings=%d",
            gate_key,
            result.passed,
            result.score,
            len(result.findings),
        )

    summary = map_gate_results_to_summary(results)
    (args.reports_dir / SUMMARY_FILENAME).write_text(json.dumps(summary, indent=2))

    logger.info("Static evaluation overall: %s", "PASS" if summary["passed"] else "FAIL")

    # Always return 0 - the task succeeds and creates the summary.
    # Downstream tasks check the results.
    return 0


if __name__ == "__main__":
    sys.exit(main())
