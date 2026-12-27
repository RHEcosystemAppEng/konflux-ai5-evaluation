"""Exercise MCP scorecard checks through their probes and fact generation."""

from contextlib import contextmanager, redirect_stderr
from datetime import date
import importlib
import importlib.util
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_task_package(name: str) -> None:
    directory = ROOT / "task" / name.replace("_", "-")
    spec = importlib.util.spec_from_file_location(
        name, directory / "__init__.py", submodule_search_locations=[str(directory)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)


for package in ("mcp_conformance_eval", "generate_compass_facts", "publish_to_compass"):
    load_task_package(package)

http_checks = importlib.import_module("mcp_conformance_eval.scripts.checks.http_checks")
tool_checks = importlib.import_module("mcp_conformance_eval.scripts.checks.tool_checks")
conformance_probe = importlib.import_module("mcp_conformance_eval.scripts.probes.conformance_eval_probe")
collect_reports = importlib.import_module("mcp_conformance_eval.scripts.probes.collect_reports")
fact_generator = importlib.import_module("generate_compass_facts.scripts.generator")
load_summary = importlib.import_module("generate_compass_facts.scripts.load_summary")
scorecard = importlib.import_module("generate_compass_facts.scripts.scorecard")
fact_validator = importlib.import_module("publish_to_compass.scripts.compass_fact_validator")


@contextmanager
def http_responses(handler):
    client = httpx.Client
    with patch.object(
        httpx, "Client", side_effect=lambda **options: client(transport=httpx.MockTransport(handler), **options)
    ):
        yield


class OAuthResourceServerTests(unittest.TestCase):
    endpoint = "https://mcp.example.test/api/mcp"
    issuer = "https://issuer.example.test/tenant"
    metadata_url = "https://mcp.example.test/metadata"
    challenge = f'Bearer resource_metadata="{metadata_url}"'

    def run_probe(self, handler, **overrides):
        options = dict(
            resource_url=self.endpoint,
            expected_issuer=self.issuer,
        )
        options.update(overrides)
        with http_responses(handler):
            return http_checks.check_oauth_resource_server(
                http_checks.OAuthProbeConfig(**options), timeout=1, probe_deadline=None
            )

    def test_challenge_uses_advertised_metadata_without_sending_credentials(self):
        requests = []

        def handler(request):
            requests.append(request.method)
            self.assertNotIn("authorization", request.headers)
            if request.method == "POST":
                self.assertEqual(json.loads(request.content)["method"], "initialize")
                return httpx.Response(
                    401,
                    headers=[
                        ("WWW-Authenticate", 'Basic realm="something,else"'),
                        (
                            "WWW-Authenticate",
                            f'Bearer realm="mcp", resource_metadata="{self.metadata_url}"',
                        ),
                    ],
                )
            self.assertEqual(str(request.url), self.metadata_url)
            return httpx.Response(200, json={"resource": self.endpoint, "authorization_servers": [self.issuer]})

        self.assertEqual(self.run_probe(handler).status, "pass")
        self.assertEqual(requests, ["POST", "GET"])

    def test_metadata_on_another_origin_is_not_fetched(self):
        def handler(request):
            self.assertEqual(str(request.url), self.endpoint)
            self.assertEqual(request.method, "POST")
            return httpx.Response(
                401, headers={"WWW-Authenticate": 'Bearer resource_metadata="https://metadata.example.test/prm"'}
            )

        outcome = self.run_probe(handler)
        self.assertEqual(outcome.status, "not_evaluated")
        self.assertIn("must use the MCP endpoint's HTTPS origin", outcome.reason)

    def test_invalid_challenges_fail_before_fetching_metadata(self):
        for header in (
            "Basic",
            'Bearer realm="mcp"',
            "Bearer realm=example, resource_metadata=https://mcp.example.test/metadata",
            f'{self.challenge}, DPoP resource_metadata="https://mcp.example.test/another-metadata"',
        ):
            with self.subTest(header=header):

                def handler(request):
                    self.assertEqual(request.method, "POST")
                    return httpx.Response(401, headers={"WWW-Authenticate": header})

                self.assertEqual(self.run_probe(handler).status, "fail")

    def test_advertised_metadata_must_include_the_configured_issuer(self):
        def handler(request):
            if request.method == "POST":
                return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
            self.assertEqual(str(request.url), self.metadata_url)
            return httpx.Response(200, json={"resource": self.endpoint, "authorization_servers": [self.issuer]})

        self.assertEqual(self.run_probe(handler).status, "pass")
        self.assertEqual(self.run_probe(handler, expected_issuer="https://other.example.test").status, "fail")

    def test_blank_or_invalid_expected_issuer_stops_before_network_access(self):
        for issuer in ("", "http://issuer.example.test"):
            with self.subTest(issuer=issuer):
                outcome = self.run_probe(
                    lambda request: self.fail("Invalid issuer must stop the probe before a request"),
                    expected_issuer=issuer,
                )
                self.assertEqual(outcome.status, "not_evaluated")

    def test_probe_cli_requires_the_expected_issuer(self):
        stderr = StringIO()
        with redirect_stderr(stderr), self.assertRaises(SystemExit) as error:
            conformance_probe.main([
                "--server-url", "http://internal.example.test/mcp",
                "--reports-dir", ".",
                "--oauth-resource-url", self.endpoint,
            ])
        self.assertEqual(error.exception.code, 2)
        self.assertIn("required: --oauth-expected-issuer", stderr.getvalue())

    def test_open_endpoint_and_invalid_metadata_fail(self):
        self.assertEqual(self.run_probe(lambda request: httpx.Response(200)).status, "fail")

        def handler(request):
            if request.method == "POST":
                return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
            return httpx.Response(
                200, json={"resource": "https://different.example.test", "authorization_servers": [self.issuer]}
            )

        self.assertEqual(self.run_probe(handler).status, "fail")

    def test_validates_optional_oauth_metadata_fields_when_present(self):
        cases = (
            ({"scopes_supported": ["tools:read"], "jwks_uri": "https://mcp.example.test/jwks", "extension": 1}, None),
            ({"scopes_supported": "tools:read"}, "scopes_supported"),
            ({"jwks_uri": "http://mcp.example.test/jwks"}, "jwks_uri"),
            ({"dpop_bound_access_tokens_required": "true"}, "dpop_bound_access_tokens_required"),
            ({"resource_signing_alg_values_supported": ["none"]}, "resource_signing_alg_values_supported"),
            ({"resource_name#en": []}, "resource_name#en"),
        )
        for optional_fields, invalid_field in cases:
            with self.subTest(optional_fields=optional_fields):

                def handler(request):
                    if request.method == "POST":
                        return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
                    return httpx.Response(200, json={
                        "resource": self.endpoint, "authorization_servers": [self.issuer], **optional_fields,
                    })

                outcome = self.run_probe(handler)
                self.assertEqual(outcome.status, "fail" if invalid_field else "pass")
                if invalid_field:
                    self.assertIn(invalid_field, outcome.reason)
                    self.assertEqual(outcome.findings[0]["rule_id"], "oauth-metadata-schema")

    def test_metadata_redirect_is_not_followed(self):
        visited = []

        def handler(request):
            visited.append(request.url.host)
            if request.method == "POST":
                return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
            return httpx.Response(302, headers={"Location": "https://another.example.test/prm"})

        self.assertEqual(self.run_probe(handler).status, "not_evaluated")
        self.assertEqual(visited, ["mcp.example.test", "mcp.example.test"])

    def test_conformance_entry_point_runs_oauth_with_the_other_checks(self):
        for reachable in (True, False):
            with self.subTest(reachable=reachable), TemporaryDirectory() as directory:
                hosts = []

                def handler(request):
                    hosts.append(request.url.host)
                    if request.url.host == "internal.example.test":
                        if not reachable:
                            raise httpx.ConnectError("fixture service unavailable", request=request)
                        if request.method == "GET":
                            return httpx.Response(404)
                        return httpx.Response(200, json={})
                    if request.method == "POST":
                        return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
                    return httpx.Response(
                        200, json={"resource": self.endpoint, "authorization_servers": [self.issuer]}
                    )

                argv = [
                    "probe",
                    "--server-url",
                    "http://internal.example.test/mcp",
                    "--reports-dir",
                    directory,
                    "--oauth-resource-url",
                    self.endpoint,
                    "--oauth-expected-issuer",
                    self.issuer,
                ]
                with http_responses(handler), patch.object(sys, "argv", argv):
                    self.assertEqual(conformance_probe.main(), 0)
                outcomes = [json.loads(path.read_text()) for path in Path(directory).glob("*-check.json")]
                statuses = {outcome["check"]: outcome["status"] for outcome in outcomes}
                self.assertEqual(set(statuses), set(conformance_probe.CONFORMANCE_EVAL_CHECKS))
                if reachable:
                    self.assertEqual(statuses[http_checks.OAUTH_RESOURCE_SERVER_CHECK], "pass")
                else:
                    self.assertEqual(set(statuses.values()), {"not_evaluated"})
                    self.assertEqual(hosts, ["internal.example.test"])

    def test_probe_all_accepts_the_existing_arguments_without_an_oauth_config(self):
        def handler(request):
            self.assertEqual(request.url.host, "internal.example.test")
            return httpx.Response(404) if request.method == "GET" else httpx.Response(200, json={})

        with http_responses(handler):
            outcomes = conformance_probe.probe_all(
                "http://internal.example.test/mcp", timeout=1, openapi_url=None, probe_deadline=None
            )
        statuses = {outcome.check: outcome.status for outcome in outcomes}
        self.assertEqual(set(statuses), set(conformance_probe.CONFORMANCE_EVAL_CHECKS))
        self.assertEqual(statuses[http_checks.OAUTH_RESOURCE_SERVER_CHECK], "not_evaluated")


class AnnotationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.case = tool_checks.ToolAnnotationFixture.model_validate(
            {
                "inventory_as": "inventory",
                "identities": {"inventory": "list", "inspector": "look", "writer": "write"},
                "tools": {
                    "inspect": {
                        "allowed_as": "inspector",
                        "denied_as": "writer",
                        "observe_as": "inspector",
                        "observe": {"name": "inspect"},
                    },
                    "add": {
                        "arguments": {"record": "sample"},
                        "allowed_as": "writer",
                        "denied_as": "inspector",
                        "observe_as": "inspector",
                        "observe": {"name": "inspect"},
                    },
                },
            }
        )
        self.annotations = {
            "inspect": {"readOnlyHint": True, "destructiveHint": False},
            "add": {"readOnlyHint": False, "destructiveHint": False},
        }
        self.policy = {"inspect": "Bearer look", "add": "Bearer write"}
        self.state = {"base": {"value": 1}}
        self.remove_existing = False
        self.list_pages = 0
        self.calls = []

    def handler(self, request):
        rpc = json.loads(request.content)
        identity = request.headers.get("Authorization")
        method = rpc["method"]
        if method == "initialize":
            result = {"protocolVersion": rpc["params"]["protocolVersion"]}
        elif method == "notifications/initialized":
            return httpx.Response(202)
        elif method == "tools/list":
            self.assertEqual(identity, "Bearer list")
            self.list_pages += 1
            if rpc["params"].get("cursor"):
                result = {"tools": [{"name": "add", "annotations": self.annotations["add"]}]}
            else:
                result = {
                    "tools": [{"name": "inspect", "annotations": self.annotations["inspect"]}],
                    "nextCursor": "next",
                }
        else:
            tool = rpc["params"]["name"]
            self.calls.append((tool, identity))
            if self.policy[tool] is not None and self.policy[tool] != identity:
                return httpx.Response(403)
            if tool == "add":
                if self.remove_existing:
                    self.state.pop("base", None)
                self.state[rpc["params"]["arguments"]["record"]] = {"value": 2}
            result = {"structuredContent": self.state}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": rpc["id"], "result": result})

    def run_probe(self):
        with http_responses(self.handler):
            return tool_checks._evaluate_tool_annotation_fixture(self.case, server_url="https://mcp.example.test/mcp")

    def test_pass_reads_all_pages_and_uses_distinct_permissions(self):
        self.assertEqual(self.run_probe().status, "pass")
        self.assertEqual(self.list_pages, 2)
        self.assertIn(("inspect", "Bearer write"), self.calls)
        self.assertIn(("add", "Bearer look"), self.calls)
        self.assertIn("sample", self.state)

    def test_observer_array_reports_the_expected_object_shape(self):
        self.state = [{"value": 1}]
        outcome = self.run_probe()
        self.assertEqual(outcome.status, "not_evaluated")
        self.assertIn("expected a JSON object keyed by record ID", outcome.reason)

    def test_read_only_tool_that_changes_state_fails(self):
        self.annotations["add"]["readOnlyHint"] = True
        outcome = self.run_probe()
        self.assertEqual(outcome.status, "fail")
        self.assertIn("readOnlyHint=true", outcome.reason)

    def test_destructive_mutation_fails_a_non_destructive_claim(self):
        self.remove_existing = True
        self.assertIn("destructiveHint=false", self.run_probe().reason)

    def test_allowed_restricted_call_fails(self):
        self.policy["add"] = None
        self.assertIn("restricted identity successfully called", self.run_probe().reason)

    def test_restricted_error_checks_for_state_change(self):
        for changed, expected in ((True, "fail"), (False, "not_evaluated")):
            with self.subTest(changed=changed):
                self.state = {"base": {"value": 1}}

                def handler(request):
                    params = json.loads(request.content).get("params", {})
                    if params.get("name") == "add" and request.headers.get("Authorization") == "Bearer look":
                        if changed:
                            self.state["sample"] = {"value": 2}
                        return httpx.Response(500)
                    return self.handler(request)

                with http_responses(handler):
                    outcome = tool_checks._evaluate_tool_annotation_fixture(
                        self.case, server_url="https://mcp.example.test/mcp"
                    )
                self.assertEqual(outcome.status, expected)
                reason = "changed observed state" if changed else "recognizable policy denial"
                self.assertIn(reason, outcome.reason)

    def test_missing_hints_fail_without_calling_the_tool(self):
        del self.annotations["add"]["destructiveHint"]
        self.assertEqual(self.run_probe().status, "fail")
        self.assertFalse(any(name == "add" for name, _ in self.calls))

    def test_missing_fixture_case_is_not_evaluated(self):
        del self.case.tools["add"]
        self.assertEqual(self.run_probe().status, "not_evaluated")

    def test_denial_without_distinct_per_tool_permissions_is_not_evaluated(self):
        self.case.identities["restricted"] = None
        self.case.tools["add"].denied_as = "restricted"
        outcome = self.run_probe()
        self.assertEqual(outcome.status, "not_evaluated")
        self.assertIn("different tool", outcome.reason)

    def test_failed_identity_is_initialized_once_across_tool_cases(self):
        attempts = 0

        def handler(request):
            nonlocal attempts
            if request.headers.get("Authorization") == "Bearer look" and json.loads(request.content)["method"] == "initialize":
                attempts += 1
                return httpx.Response(401)
            return self.handler(request)

        with http_responses(handler):
            outcome = tool_checks._evaluate_tool_annotation_fixture(self.case, server_url="https://mcp.example.test/mcp")
        self.assertEqual(outcome.status, "not_evaluated")
        self.assertEqual(attempts, 1)

    def test_missing_fixture_never_calls_the_server(self):
        with TemporaryDirectory() as directory, patch.object(tool_checks, "MCPClient") as client:
            result = tool_checks.check_tool_annotation_policy(
                Path(directory) / "missing.yaml", server_url="http://internal.example.test/mcp", probe_deadline=None
            )
            self.assertEqual(result.status, "not_evaluated")
            client.assert_not_called()

    def test_fixture_cannot_override_the_task_endpoint(self):
        with TemporaryDirectory() as directory, patch.object(tool_checks, "MCPClient") as client:
            path = Path(directory) / "cases.yaml"
            inputs = self.conformance_fixture_inputs()
            inputs["server_url"] = "https://other.example.test/mcp"
            path.write_text(yaml.safe_dump(inputs))
            result = tool_checks.check_tool_annotation_policy(
                path, server_url="https://mcp.example.test/mcp", probe_deadline=None
            )
            self.assertEqual(result.status, "not_evaluated")
            self.assertIn("could not be read or validated", result.reason)
            client.assert_not_called()

    def test_infinite_fixture_timeouts_are_not_evaluated(self):
        with TemporaryDirectory() as directory, patch.object(tool_checks, "MCPClient") as client:
            path = Path(directory) / "cases.yaml"
            for field in ("request_timeout", "total_timeout"):
                with self.subTest(field=field):
                    path.write_text(yaml.safe_dump({
                        "inventory_as": "test", "identities": {"test": None}, "tools": {}, field: float("inf"),
                    }))
                    result = tool_checks.check_tool_annotation_policy(
                        path, server_url="http://internal.example.test/mcp", probe_deadline=None
                    )
                    self.assertEqual(result.status, "not_evaluated")
                    self.assertIn("could not be read or validated", result.reason)
            client.assert_not_called()

    def conformance_fixture_inputs(self):
        inputs = self.case.model_dump(exclude={"identities"})
        inputs["identities"] = {name: value.get_secret_value() for name, value in self.case.identities.items()}
        return inputs

    def run_conformance_entry_point(self, fixture_inputs):
        endpoint = OAuthResourceServerTests.endpoint
        issuer = OAuthResourceServerTests.issuer
        listed_tools = False
        rate_limited = False

        def handler(request):
            nonlocal listed_tools, rate_limited
            if rate_limited:
                return httpx.Response(429)
            if request.url.host != "internal.example.test":
                if request.method == "GET":
                    self.assertEqual(str(request.url), OAuthResourceServerTests.metadata_url)
                    self.assertNotIn("authorization", request.headers)
                    return httpx.Response(200, json={"resource": endpoint, "authorization_servers": [issuer]})
                self.assertEqual(str(request.url), endpoint)
                if "authorization" not in request.headers:
                    return httpx.Response(401, headers={"WWW-Authenticate": OAuthResourceServerTests.challenge})
                return self.handler(request)
            if request.method == "GET":
                return httpx.Response(404)

            rpc = json.loads(request.content)
            reply = {"jsonrpc": "2.0", "id": rpc.get("id")}
            if rpc["method"] == "initialize":
                reply["result"] = {"protocolVersion": rpc["params"]["protocolVersion"], "capabilities": {}, "serverInfo": {}}
            elif rpc["method"] == "notifications/initialized":
                return httpx.Response(202)
            elif rpc["method"] == "tools/list" and rpc["jsonrpc"] == "2.0":
                if listed_tools:
                    rate_limited = True
                    return httpx.Response(429)
                listed_tools = True
                reply["result"] = {"tools": []}
            else:
                reply["error"] = {"code": -32601}
            return httpx.Response(200, json=reply)

        with TemporaryDirectory() as directory, http_responses(handler):
            path = Path(directory) / "cases.yaml"
            path.write_text(yaml.safe_dump(fixture_inputs))
            argv = ["probe", "--server-url", "http://internal.example.test/mcp", "--reports-dir", directory,
                    "--oauth-resource-url", endpoint, "--oauth-expected-issuer", issuer,
                    "--tool-check-fixture", str(path)]
            with patch.object(sys, "argv", argv):
                self.assertEqual(conformance_probe.main(), 0)
            return {
                path.name.removesuffix("-check.json"): json.loads(path.read_text())
                for path in Path(directory).glob("*-check.json")
            }

    def test_conformance_entry_point_runs_both_checks_on_the_task_endpoint(self):
        reports = self.run_conformance_entry_point(self.conformance_fixture_inputs())
        report = reports[tool_checks.TOOL_ANNOTATION_POLICY_CHECK]
        self.assertEqual(report["check"], tool_checks.TOOL_ANNOTATION_POLICY_CHECK)
        self.assertEqual(report["status"], "pass")
        self.assertNotIn("Bearer", json.dumps(report))
        self.assertEqual(reports["oauth-resource-server"]["status"], "pass")
        self.assertEqual(reports["rate-limiting"]["status"], "pass")

    def test_conformance_entry_point_keeps_reports_when_fixture_arguments_are_invalid(self):
        for location in ("tool", "observer"):
            for value in (date(2026, 12, 23), float("inf")):
                with self.subTest(location=location, value=value):
                    inputs = self.conformance_fixture_inputs()
                    case = inputs["tools"]["add"]
                    call = case["observe"] if location == "observer" else case
                    call["arguments"] = {"nested": {"value": value}}

                    reports = self.run_conformance_entry_point(inputs)
                    self.assertEqual(set(reports), set(conformance_probe.CONFORMANCE_EVAL_CHECKS))
                    report = reports[tool_checks.TOOL_ANNOTATION_POLICY_CHECK]
                    self.assertEqual(report["status"], "not_evaluated")
                    self.assertIn("could not be read or validated", report["reason"])
                    self.assertEqual(reports["rate-limiting"]["status"], "pass")
        self.assertEqual(self.list_pages, 0)
        self.assertEqual(self.calls, [])


class ScorecardFactTests(unittest.TestCase):
    def test_tool_check_facts_cover_all_outcomes(self):
        phase_map = scorecard.load_scorecard(ROOT / "task/generate-compass-facts/config/scorecard.yaml")["phases"]
        fact_ref = "abevalflow:default/mcp_tool_annotations_accurate_and_gateable"
        entity_ref = "mcpserver:ai5-marketplace/mcp-test-server"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            summary_file = root / "conformance-eval-summary.json"
            for status in ("pass", "fail", "not_evaluated"):
                with self.subTest(status=status):
                    summary_file.write_text(json.dumps({
                        "phase": "conformance-eval",
                        "passed": status == "pass",
                        "checks": [
                            {"check": tool_checks.TOOL_ANNOTATION_POLICY_CHECK, "status": status, "passed": status == "pass"}
                        ],
                    }))
                    phase = load_summary.load_phase_summary(summary_file, phase_map)
                    facts_dir = root / "facts"
                    fact_generator.generate_mcp_eval_fact_files([phase], facts_dir, entity_ref, phase_map)
                    files = list(facts_dir.glob("*.json"))
                    if status == "not_evaluated":
                        self.assertEqual(files, [])
                    else:
                        self.assertEqual(len(files), 1)
                        (fact,) = fact_validator.validate_compass_fact_file(files[0])["facts"]
                        self.assertEqual(fact["factRef"], fact_ref)
                        self.assertEqual(fact["entityRef"], entity_ref)
                        self.assertEqual(fact["data"]["status"], status)
                        self.assertEqual(fact["data"]["passed"], status == "pass")

    def test_phase_reports_and_fact_payloads_cover_all_outcomes_on_rerun(self):
        phase_map = scorecard.load_scorecard(ROOT / "task/generate-compass-facts/config/scorecard.yaml")["phases"]
        fact_ref = "abevalflow:default/mcp_oauth_resource_server"
        entity_ref = "mcpserver:ai5-marketplace/mcp-test-server"
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for status in ("pass", "pass", "fail", "not_evaluated"):
                conformance = {
                    "phase": "conformance-eval",
                    "passed": status != "fail",
                    "checks": [
                        {
                            "check": http_checks.OAUTH_RESOURCE_SERVER_CHECK,
                            "status": status,
                            "passed": status == "pass",
                            "message": "OAuth outcome",
                        },
                        {"check": "http-support", "status": "pass", "passed": True},
                    ],
                }
                path = root / "conformance-eval.json"
                path.write_text(json.dumps(conformance))
                result = load_summary.load_phase_summary(path, phase_map)
                out = root / "facts"
                fact_generator.generate_mcp_eval_fact_files([result], out, entity_ref, phase_map)
                payloads = [fact_validator.validate_compass_fact_file(path) for path in out.glob("*.json")]
                self.assertTrue(all(payload["cache"] and len(payload["facts"]) == 1 for payload in payloads))
                facts = {payload["facts"][0]["factRef"]: payload["facts"][0] for payload in payloads}
                self.assertIn("abevalflow:default/mcp_http_support", facts)
                if status == "not_evaluated":
                    self.assertEqual(len(payloads), 1)
                    self.assertNotIn(fact_ref, facts)
                else:
                    self.assertEqual(len(payloads), 2)
                    fact = facts[fact_ref]
                    self.assertEqual(fact["entityRef"], entity_ref)
                    self.assertEqual(fact["data"]["status"], status)
                    self.assertEqual(fact["data"]["passed"], status == "pass")
                    self.assertEqual(
                        set(fact["data"]), {"status", "passed", "score", "message", "source", "evaluated_at"}
                    )

    @unittest.skipUnless(
        importlib.util.find_spec("abevalflow"), "The gate runner needs the MCP image's abevalflow package"
    )
    def test_gate_summary_distinguishes_unevaluated_oauth_from_failure(self):
        runner = importlib.import_module("mcp_conformance_eval.scripts.runners.conformance_eval_gate")
        oauth = http_checks.OAUTH_RESOURCE_SERVER_CHECK
        existing = dict.fromkeys(
            (check for check in conformance_probe.CONFORMANCE_EVAL_CHECKS if check != oauth), "pass"
        )
        cases = (
            ({**existing, oauth: "pass"}, True),
            ({**existing, oauth: "fail"}, False),
            ({**existing, oauth: "not_evaluated"}, False),
            (existing, False),
        )
        for outcomes, expected in cases:
            with self.subTest(outcomes=outcomes), TemporaryDirectory() as directory:
                path = Path(directory)
                log = path / "probe.log"
                log.write_text(
                    "".join(
                        f"===REPORT_JSON:{check}-check.json===\n"
                        f"{json.dumps({'check': check, 'status': status, 'source': 'probe'})}\n"
                        for check, status in outcomes.items()
                    )
                )
                self.assertEqual(collect_reports.collect_reports(log, path), len(outcomes))
                argv = ["gate", "--results-dir", directory, "--reports-dir", directory]
                with patch.object(sys, "argv", argv):
                    self.assertEqual(runner.main(), 0)
                summary = json.loads((path / runner.SUMMARY_FILENAME).read_text())
                self.assertEqual(summary["passed"], expected)
                check = next(item for item in summary["checks"] if item["check"] == oauth)
                self.assertEqual(check["status"], outcomes.get(oauth, "not_evaluated"))


class TaskWiringTests(unittest.TestCase):
    def test_probe_job_requires_a_staged_tool_check_secret(self):
        path = ROOT / "task/mcp-conformance-eval/mcp-conformance-eval.yaml"
        spec = yaml.safe_load(path.read_text())["spec"]
        script = next(step["script"] for step in spec["steps"] if step["name"] == "run-probe-job")
        secrets_namespace = next(param["default"] for param in spec["params"] if param["name"] == "secrets-namespace")
        with TemporaryDirectory() as directory:
            root = Path(directory)
            job_applied = root / "job-applied"
            oc = root / "oc"
            oc.write_text(
                "#!/bin/bash\n"
                'case "$1 $2" in\n'
                '  "get secret")\n'
                '    case "$FIXTURE_FAILURE" in\n'
                '      read) exit 1 ;;\n'
                '      missing-key) exit 0 ;;\n'
                '    esac\n'
                '    printf e30= ;;\n'
                '  "create secret") cat ;;\n'
                '  "apply --server-side") cat >/dev/null; [[ "$FIXTURE_FAILURE" != copy ]] ;;\n'
                '  "set env") [[ "$*" == *"MCP_TOOL_CHECK_STAGED=true"* ]] ;;\n'
                '  "apply -f") cat >/dev/null; touch "$JOB_APPLIED"; printf probe-job ;;\n'
                '  "get job") printf True ;;\n'
                '  "logs job/probe-job") printf reports ;;\n'
                '  *) exit 2 ;;\n'
                'esac\n'
            )
            oc.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{directory}:{os.environ['PATH']}",
                "TOOL_CHECK_SECRET": "server-cases",
                "SECRETS_NAMESPACE": secrets_namespace,
                "NAMESPACE": "evaluation",
                "JOB_TIMEOUT": "30",
                "PROBE_LOG_PATH": str(root / "probe.log"),
                "JOB_APPLIED": str(job_applied),
            }
            script = script.replace("$(workspaces.reports.path)", directory)
            for failure, message in (
                ("read", "Could not read required tool check Secret 'server-cases' in 'mcp-eval-secrets'"),
                ("missing-key", "has no nonempty cases.yaml key"),
                ("copy", "Could not copy cases.yaml"),
                ("", ""),
            ):
                with self.subTest(failure=failure):
                    job_applied.unlink(missing_ok=True)
                    result = subprocess.run(
                        ["bash", "-s"], input=script, env={**env, "FIXTURE_FAILURE": failure},
                        capture_output=True, text=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, int(bool(failure)), result.stderr)
                    self.assertEqual(job_applied.exists(), not failure)
                    self.assertIn(message, result.stderr)

    def test_probe_egress_is_scoped_to_its_job_type(self):
        path = ROOT / "task/create-namespace/create-namespace.yaml"
        preparation = yaml.safe_load(path.read_text())["spec"]["steps"][0]["script"]
        with TemporaryDirectory() as directory:
            preparation = preparation.replace("/tmp/network-policies", directory)
            env = {
                **os.environ,
                "SERVICE_PORT": "8080",
                "DNS_PORT": "53",
                "DNS_NAMESPACE": "kube-system",
                "LLM_AGENT_SECRET": "",
                "LLM_JUDGE_SECRET": "",
                "COMPASS_SECRET": "",
                "SECRETS_NAMESPACE": "default",
                "BACKEND_ENDPOINTS": "",
                "OPENAPI_ENDPOINTS": "",
                "OAUTH_ENDPOINTS": "192.0.2.10:443",
            }
            result = subprocess.run(
                ["bash", "-s"],
                input=preparation,
                text=True,
                capture_output=True,
                env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            policies = {
                doc["metadata"]["name"]: doc["spec"]
                for doc in yaml.safe_load_all((Path(directory) / "policies.yaml").read_text())
            }
            rejected = subprocess.run(
                ["bash", "-s"],
                input=preparation,
                text=True,
                capture_output=True,
                env={**env, "OAUTH_ENDPOINTS": "0.0.0.0/0:443"},
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("OAUTH_ENDPOINTS requires IPv4:port", rejected.stderr)
        spec = policies["mcp-eval-oauth-egress"]
        self.assertEqual(spec["podSelector"]["matchLabels"], {"abevalflow/oauth-access": "true"})
        self.assertEqual(spec["egress"][0]["to"], [{"ipBlock": {"cidr": "192.0.2.10/32"}}])
        self.assertEqual(spec["egress"][0]["ports"], [{"port": 443, "protocol": "TCP"}])

    @unittest.skipUnless(shutil.which("envsubst"), "envsubst is used by the Task images")
    def test_job_template_passes_oauth_url_and_staged_fixture_as_data(self):
        name = "mcp-conformance-eval"
        directory = ROOT / "task" / name
        task = yaml.safe_load((directory / f"{name}.yaml").read_text())
        prepare = next(step["script"] for step in task["spec"]["steps"] if step["name"] == "prepare-job")
        url = 'https://mcp.example.test/mcp?arg="x"&price=$5'
        issuer = "https://issuer.example.test"
        with TemporaryDirectory() as reports:
            script = prepare.replace("$(workspaces.reports.path)", reports)
            env = {
                **os.environ,
                "TASK_NAME": name,
                "TASK_RUN_UID": "test",
                "PIPELINE_RUN_ID": "",
                "JOB_TEMPLATE": str(directory / "templates" / f"{name}-job.yaml"),
                "JOB_TIMEOUT": "300",
                "NAMESPACE": "test",
                "IMAGE": "example.test/mcp-eval:test",
                "TIMEOUT": "30",
                "SERVER_URL": "http://internal.example.test/mcp",
                "OPENAPI_URL": "",
                "OAUTH_RESOURCE_URL_PARAM": url,
                "OAUTH_EXPECTED_ISSUER_PARAM": issuer,
                "TOOL_CHECK_SECRET": "server-specific-fixture",
            }
            output = Path(reports)
            for variable in ("OAUTH_RESOURCE_URL_PARAM", "OAUTH_EXPECTED_ISSUER_PARAM", "TOOL_CHECK_SECRET"):
                with self.subTest(empty=variable):
                    result = subprocess.run(
                        ["bash", "-s"], input=script, env={**env, variable: ""}, capture_output=True, text=True
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertIn("must be set", result.stderr)
                    self.assertFalse((output / "conformance-eval-job.yaml").exists())

            subprocess.run(
                ["bash", "-s"],
                input=script,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            rendered = (output / "conformance-eval-job.yaml").read_text()
            template = yaml.safe_load(rendered)["spec"]["template"]
            self.assertEqual(template["metadata"]["labels"], {
                "abevalflow/mcp-client": "true",
                "abevalflow/openapi-access": "true",
                "abevalflow/oauth-access": "true",
            })
            pod = template["spec"]
            container = pod["containers"][0]
            self.assertEqual(pod["volumes"][0]["secret"], {"secretName": "server-specific-fixture", "optional": True})
            self.assertEqual(container["volumeMounts"][0]["mountPath"], "/var/run/mcp-tool-check")
            (script,) = container["args"]
            self.assertEqual(container["env"], [{"name": "HOME", "value": "/tmp"}])

            python = output / "python"
            python.write_text('#!/bin/bash\nprintf \'%s\\0\' "$@" > "$PROBE_ARGS"\n')
            python.chmod(0o755)
            captured = output / "probe-args"
            script = script.replace("$$", "$").replace('REPORTS_DIR="/tmp/reports"', 'REPORTS_DIR="$PWD/reports"')
            oauth_args = ["--oauth-resource-url", url, "--oauth-expected-issuer", issuer]
            for staged, fixture_args in (
                ("true", ["--tool-check-fixture", "/var/run/mcp-tool-check/cases.yaml"]),
                ("false", []),
            ):
                with self.subTest(staged=staged):
                    subprocess.run(
                        [*container["command"], script],
                        cwd=output,
                        env={**os.environ, "PATH": f"{output}:{os.environ['PATH']}", "PROBE_ARGS": str(captured),
                             "MCP_TOOL_CHECK_STAGED": staged},
                        capture_output=True,
                        check=True,
                    )
                    expected = oauth_args + fixture_args
                    self.assertEqual(captured.read_text().split("\0")[-len(expected) - 1:-1], expected)


if __name__ == "__main__":
    unittest.main()
