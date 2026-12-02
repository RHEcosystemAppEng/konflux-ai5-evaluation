"""Evaluate the results of the direct MCP conformance checks."""

from pathlib import Path

from abevalflow.gates.base import GateResult
from abevalflow.schemas import GatePolicy

from ..checks import CONFORMANCE_EVAL_CHECKS
from .conformance_eval_gate import ConformanceEvalGate


def run_conformance_eval(reports_dir: Path, policy: GatePolicy) -> list[GateResult]:
    """Evaluate each registered conformance check in order."""
    return [ConformanceEvalGate(check).evaluate(reports_dir, policy) for check in CONFORMANCE_EVAL_CHECKS]
