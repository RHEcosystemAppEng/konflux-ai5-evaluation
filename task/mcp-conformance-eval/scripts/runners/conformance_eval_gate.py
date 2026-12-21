#!/usr/bin/env python3
"""Run the MCP conformance evaluation gates over the three-state check result files.

Reads the ``<check>-check.json`` files produced by the conformance probe, evaluates
each gate, and writes the following files.

- ``<check>-result.json`` per gate (the full GateResult) → results directory
- ``conformance-eval-summary.json`` (overall pass/fail + per-check summary) → reports directory

All checks always run and results (pass/fail/not_evaluated) are logged. Summary is
always created. The task itself does not fail based on check results.

Usage:
    python -m mcp_conformance_eval.scripts.runners.conformance_eval_gate --results-dir <dir> --reports-dir <dir>
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from abevalflow.gates.base import Finding, GateMode, GateResult, GateType, Severity
from abevalflow.observability.decorators import timed_gate
from abevalflow.schemas import GatePolicy

from ..checks import CONFORMANCE_EVAL_CHECKS
from ..models import STATUS_FAIL, STATUS_NOT_EVALUATED, STATUS_PASS, VALID_STATUSES, result_filename

logger = logging.getLogger(__name__)

SUMMARY_FILENAME = "conformance-eval-summary.json"
_SEVERITY_WEIGHT = {
    Severity.CRITICAL: 0.0,
    Severity.HIGH: 0.25,
    Severity.MEDIUM: 0.5,
    Severity.LOW: 0.75,
    Severity.INFO: 0.9,
}


def _failure_score(findings: list[Finding]) -> float:
    if not findings:
        return 0.0
    return sum(_SEVERITY_WEIGHT[f.severity] for f in findings) / len(findings)


def _coerce_severity(value: object) -> Severity:
    try:
        return Severity(str(value).lower().strip())
    except ValueError:
        return Severity.INFO


class ConformanceEvalGate:
    """Evaluate one check result file using its three-state status."""

    def __init__(self, check: str) -> None:
        self.check = check
        self.result_filename = result_filename(check)

    def _result(
        self,
        *,
        passed: bool,
        score: float,
        mode: GateMode,
        status: str,
        reason: str,
        source: str,
        findings: list[Finding],
    ) -> GateResult:
        return GateResult(
            gate_type=GateType.QUALITY,
            gate_name="quality",
            policy_key=self.check,
            passed=passed,
            score=score,
            mode=mode,
            findings=findings,
            details={"check": self.check, "status": status, "source": source, "reason": reason},
            message=f"{self.check}: {status.upper()} - {reason}" if reason else f"{self.check}: {status.upper()}",
        )

    @timed_gate
    def evaluate(self, reports_dir: Path, policy: GatePolicy) -> GateResult:
        mode = policy.get_gate_policy("quality").mode
        path = reports_dir / self.result_filename

        if not path.is_file():
            return self._result(
                passed=True,
                score=1.0,
                mode=mode,
                status=STATUS_NOT_EVALUATED,
                reason=f"{self.result_filename} not found (check did not run)",
                source="none",
                findings=[],
            )

        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError) as exc:
            # An unreadable result scores zero and blocks only in block mode.
            logger.error("Failed to read %s: %s", path, exc)
            return self._result(
                passed=mode != GateMode.BLOCK,
                score=0.0,
                mode=mode,
                status=STATUS_FAIL,
                reason=f"could not parse {self.result_filename}: {exc}",
                source="none",
                findings=[],
            )

        status = data.get("status", STATUS_NOT_EVALUATED)
        reason = data.get("reason", "")
        source = data.get("source", "probe")
        findings = [
            Finding(
                severity=_coerce_severity(f.get("severity")),
                message=f.get("message", ""),
                location=f.get("file_path") or f.get("location"),
                rule_id=f.get("rule_id", "unknown"),
                details=f,
            )
            for f in data.get("findings", [])
        ]

        if status in (STATUS_PASS, STATUS_NOT_EVALUATED):
            return self._result(
                passed=True, score=1.0, mode=mode, status=status, reason=reason, source=source, findings=findings
            )

        return self._result(
            passed=mode != GateMode.BLOCK,
            score=_failure_score(findings),
            mode=mode,
            status=STATUS_FAIL,
            reason=reason,
            source=source,
            findings=findings,
        )


def run_conformance_eval(reports_dir: Path, policy: GatePolicy) -> list[GateResult]:
    """Evaluate each registered conformance check in order."""
    return [ConformanceEvalGate(check).evaluate(reports_dir, policy) for check in CONFORMANCE_EVAL_CHECKS]


def map_gate_results_to_summary(results: list[GateResult]) -> dict:
    """Map conformance gate results to the evaluation summary."""
    checks = []
    for result in results:
        status = result.details.get("status", "unknown")
        is_not_evaluated = status == STATUS_NOT_EVALUATED
        checks.append(
            {
                "check": result.get_policy_key(),
                "status": status,
                "passed": False if is_not_evaluated else result.passed,
                "score": 0.0 if is_not_evaluated else result.score,
                "findings": len(result.findings),
                "source": result.details.get("source"),
                "message": result.message,
            }
        )

    return {
        "phase": "conformance-eval",
        "passed": all(check["passed"] for check in checks),
        "counts": {
            status: sum(1 for check in checks if check["status"] == status) for status in VALID_STATUSES
        },
        "checks": checks,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run MCP conformance evaluation gates")
    parser.add_argument(
        "--results-dir",
        type=Path,
        required=True,
        help="Directory holding the conformance evaluation check result files (input)",
    )
    parser.add_argument(
        "--reports-dir",
        type=Path,
        required=True,
        help="Directory for writing the summary JSON file (output)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    if not args.results_dir.is_dir():
        logger.error("Not a directory: %s", args.results_dir)
        return 1

    args.reports_dir.mkdir(parents=True, exist_ok=True)

    policy = GatePolicy(default_mode=GateMode.BLOCK)
    results = run_conformance_eval(args.results_dir, policy)

    for result in results:
        check_key = result.get_policy_key()
        status = result.details.get("status", "unknown")
        (args.results_dir / f"{check_key}-result.json").write_text(result.model_dump_json(indent=2))
        logger.info("%s: status=%s passed=%s score=%.2f", check_key, status, result.passed, result.score)

    summary = map_gate_results_to_summary(results)
    (args.reports_dir / SUMMARY_FILENAME).write_text(json.dumps(summary, indent=2))

    logger.info("Conformance evaluation overall: %s (%s)", "PASS" if summary["passed"] else "FAIL", summary["counts"])

    # Always return 0 - the task succeeds and creates the summary.
    # Downstream tasks check the results.
    return 0


if __name__ == "__main__":
    sys.exit(main())
