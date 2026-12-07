"""Static evaluation license-compliance gate.

Reads license-scan.json from the static license scanner and converts it into a
standardized GateResult. Fails in block mode when the top-level declared license
is missing or not in the allow-list (emitted as a HIGH finding by the scanner).

ADR static evaluation: "License compliance - verify the MCP server's top-level declared
license against a list of approved/supported licenses ... Scoped to the
top-level declared license only; transitive dependency license scanning is out
of scope."
"""

from __future__ import annotations

from pathlib import Path

from abevalflow.gates.base import GateResult
from abevalflow.gates.security.base import SecurityGate
from abevalflow.observability.decorators import timed_gate
from abevalflow.schemas import GatePolicy

class LicenseGate(SecurityGate):
    """Top-level declared-license allow-list gate (licensee-backed)."""

    name = "mcp-license"
    scan_filename = "license-scan.json"

    @timed_gate
    def evaluate(
        self,
        reports_dir: Path,
        policy: GatePolicy,
    ) -> GateResult:
        """Evaluate the license allow-list scan."""
        return self.evaluate_scan_json(reports_dir, policy)
