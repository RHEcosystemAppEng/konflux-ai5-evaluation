"""Offline regression tests for the MCP probe and gate reports."""

import json
import sys
import tempfile
import unittest
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCORECARD = ROOT / "task/generate-compass-facts/config/scorecard.yaml"
PHASES = yaml.safe_load(SCORECARD.read_text())["phases"]


def import_from_checkout(module):
    # pytest and unittest add different directories to the import path.
    with patch.object(sys, "path", [str(ROOT), *sys.path]):
        return import_module(f"task.{module}")


probe = import_from_checkout(
    "mcp-conformance-eval.scripts.probes.conformance_eval_probe"
)
transport = import_from_checkout("mcp-conformance-eval.scripts.mcp_client")
tool_checks = import_from_checkout("mcp-conformance-eval.scripts.checks.tool_checks")


def rpc_reply(status, message=None):
    return transport.RpcResponse(status, {}, "application/json", message)


def probe_with_discovery(discovery, *, malformed_reply=None):
    with patch.object(probe, "MCPClient", autospec=True) as mock_client:
        client = mock_client.return_value
        client.__enter__.return_value = client
        client.endpoint_url = "http://mcp.example.test/mcp"
        client.protocol_version = transport.DEFAULT_PROTOCOL_VERSION
        client.negotiated_version = client.protocol_version
        client.initialize.return_value = rpc_reply(
            200,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "protocolVersion": client.protocol_version,
                    "capabilities": {},
                    "serverInfo": {"name": "stub"},
                },
            },
        )
        client.send_initialized.return_value = rpc_reply(202)
        client.post.side_effect = [
            rpc_reply(200, {"jsonrpc": "2.0", "id": 90, "error": {"code": -32601}}),
            malformed_reply if malformed_reply is not None else rpc_reply(400),
        ]
        client.list_all_tools.return_value = discovery
        client.list_tools.return_value = rpc_reply(429)
        client.get.return_value = (404, "", "")
        return probe.probe_all(client.endpoint_url)


class ProbeContracts(unittest.TestCase):
    def test_completed_probe_matches_registered_checks_and_scorecard(self):
        tools = [{"name": "read", "inputSchema": {"type": "object"}}]
        outcomes = probe_with_discovery((tools, "complete", ""))

        check_ids = tuple(outcome.check for outcome in outcomes)
        self.assertEqual(check_ids, probe.CONFORMANCE_EVAL_CHECKS)
        self.assertCountEqual(check_ids, PHASES["conformance-eval"]["checks"].keys())

    def test_incomplete_discovery_preserves_failures_and_defers_unproven_checks(self):
        tools = [{"name": "read", "annotations": {"readOnlyHint": True}}]
        reason = "tools/list page 2 returned HTTP 429."
        outcomes = {
            outcome.check: outcome
            for outcome in probe_with_discovery((tools, "incomplete", reason))
        }

        self.assertEqual(outcomes["schema-conformance"].status, "fail")
        self.assertEqual(
            outcomes["schema-conformance"].findings[0]["rule_id"], "schema-missing"
        )
        for check in ("tool-annotations", "openapi-conformance"):
            with self.subTest(check=check):
                self.assertEqual(outcomes[check].status, "not_evaluated")
                self.assertEqual(outcomes[check].reason, reason)

    def test_malformed_request_requires_rejection(self):
        cases = (
            (201, {"jsonrpc": "2.0", "id": 91, "result": {}}, "fail"),
            (
                201,
                {
                    "jsonrpc": "2.0",
                    "id": 91,
                    "error": {"code": -32600, "message": "Invalid Request"},
                },
                "pass",
            ),
            (400, None, "pass"),
        )
        for status, message, expected in cases:
            with self.subTest(status=status, message=message):
                outcomes = probe_with_discovery(
                    ([], "complete", ""), malformed_reply=rpc_reply(status, message)
                )
                outcome = next(o for o in outcomes if o.check == "protocol-compliance")
                self.assertEqual(outcome.status, expected)
                self.assertEqual(
                    [finding["rule_id"] for finding in outcome.findings],
                    ["error-malformed"] if expected == "fail" else [],
                )


class ToolChecks(unittest.TestCase):
    def test_present_non_object_annotations_are_malformed(self):
        valid_tool = {"name": "read", "annotations": {"readOnlyHint": True}}
        for annotations in ("invalid", None):
            with self.subTest(annotations=annotations):
                outcome = tool_checks.check_tool_annotations(
                    [{"name": "broken", "annotations": annotations}, valid_tool]
                )
                self.assertEqual(outcome.status, "fail")
                self.assertEqual(outcome.findings[0]["rule_id"], "annotation-malformed")

    def test_omitted_annotations_are_not_evaluated(self):
        outcome = tool_checks.check_tool_annotations([{"name": "read"}])
        self.assertEqual(outcome.status, "not_evaluated")

    def test_tool_schemas_require_literal_object_root(self):
        valid = {"inputSchema": {"type": "object"}}
        self.assertEqual(tool_checks.check_schema_conformance([valid]).status, "pass")
        for field, rule_id in (
            ("inputSchema", "schema-shape"),
            ("outputSchema", "output-schema-shape"),
        ):
            for schema in ({"type": ["object", "null"]}, {"properties": {}}):
                with self.subTest(field=field, schema=schema):
                    outcome = tool_checks.check_schema_conformance(
                        [{**valid, field: schema}]
                    )
                    self.assertEqual(outcome.status, "fail")
                    self.assertEqual(outcome.findings[0]["rule_id"], rule_id)


@unittest.skipUnless(
    find_spec("abevalflow"),
    "Gate tests require abevalflow from the MCP evaluation image",
)
class GateContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.results = Path(temporary.name) / "results"
        self.results.mkdir()
        self.reports = Path(temporary.name) / "reports"

    def run_gate(self, runner, phase, files):
        for filename, data in files.items():
            (self.results / filename).write_text(json.dumps(data))
        args = ["--results-dir", str(self.results), "--reports-dir", str(self.reports)]
        self.assertEqual(runner.main(args), 0)

        path = self.reports / f"{phase}-summary.json"
        load_phase_summary = import_from_checkout(
            "generate-compass-facts.scripts.load_summary"
        ).load_phase_summary
        return json.loads(path.read_text()), load_phase_summary(path, PHASES)

    def test_static_summary_preserves_blocking_findings(self):
        runner = import_from_checkout(
            "mcp-static-eval.scripts.runners.static_eval_gate"
        )
        summary, phase = self.run_gate(
            runner,
            "static-eval",
            {
                "secrets-scan.json": {
                    "findings": [{"severity": "high", "message": "Fixture finding"}]
                },
                "no-user-code-scan.json": {"findings": []},
                "license-scan.json": {"findings": []},
            },
        )

        self.assertIs(summary["passed"], False)
        self.assertEqual(
            [(check.check_id, check.status, check.score) for check in phase.checks],
            [
                ("mcp-secrets", "fail", 0.25),
                ("mcp-no-user-code", "pass", 1.0),
                ("mcp-license", "pass", 1.0),
            ],
        )

    def test_conformance_summary_preserves_indeterminate_outcomes(self):
        runner = import_from_checkout(
            "mcp-conformance-eval.scripts.runners.conformance_eval_gate"
        )
        summary, phase = self.run_gate(
            runner,
            "conformance-eval",
            {
                "http-support-check.json": {"status": "pass"},
                "rate-limiting-check.json": {"status": "not_evaluated"},
            },
        )

        self.assertIs(summary["passed"], False)
        check_count = len(PHASES["conformance-eval"]["checks"])
        self.assertEqual(
            summary["counts"], {"pass": 1, "fail": 0, "not_evaluated": check_count - 1}
        )
        check = next(
            check for check in summary["checks"] if check["check"] == "rate-limiting"
        )
        detail = json.loads((self.results / "rate-limiting-result.json").read_text())
        self.assertEqual((detail["passed"], detail["score"]), (True, 1.0))
        self.assertEqual(
            (check["status"], check["passed"], check["score"]),
            ("not_evaluated", False, 0.0),
        )
        published = next(
            check for check in phase.checks if check.check_id == "rate-limiting"
        )
        self.assertEqual((published.passed, published.score), (None, None))
