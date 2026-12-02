"""Evaluate the normalized MCP static scanner reports."""

from pathlib import Path

from abevalflow.gates.base import GateResult
from abevalflow.gates.security.base import SecurityGate
from abevalflow.schemas import GatePolicy

from .static_eval_license_gate import LicenseGate
from .static_eval_no_user_code_gate import NoUserCodeGate
from .static_eval_secrets_gate import SecretsGate

STATIC_EVAL_GATES: tuple[type[SecurityGate], ...] = (
    SecretsGate,
    NoUserCodeGate,
    LicenseGate,
)


def run_static_eval(reports_dir: Path, policy: GatePolicy) -> list[GateResult]:
    """Evaluate the static scanner results in gate order."""
    return [gate().evaluate(reports_dir, policy) for gate in STATIC_EVAL_GATES]
