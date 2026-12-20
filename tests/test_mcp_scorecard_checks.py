"""Exercise the OAuth probe through mocked HTTP responses and the fact generator."""

from contextlib import contextmanager
import importlib
import importlib.util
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
            metadata_origin=None,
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
                            'Bearer realm="mcp", resource_metadata="https://metadata.example.test/prm"',
                        ),
                    ],
                )
            self.assertEqual(str(request.url), "https://metadata.example.test/prm")
            return httpx.Response(200, json={"resource": self.endpoint, "authorization_servers": [self.issuer]})

        self.assertEqual(self.run_probe(handler, metadata_origin="https://metadata.example.test").status, "pass")
        self.assertEqual(requests, ["POST", "GET"])
        requests.clear()
        self.assertEqual(self.run_probe(handler).status, "not_evaluated")
        self.assertEqual(requests, ["POST"])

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
        self.assertEqual(self.run_probe(handler, expected_issuer=None).status, "not_evaluated")
        self.assertEqual(self.run_probe(handler, expected_issuer="https://other.example.test").status, "fail")

    def test_open_endpoint_and_invalid_metadata_fail(self):
        self.assertEqual(self.run_probe(lambda request: httpx.Response(200)).status, "fail")

        def handler(request):
            if request.method == "POST":
                return httpx.Response(401, headers={"WWW-Authenticate": self.challenge})
            return httpx.Response(
                200, json={"resource": "https://different.example.test", "authorization_servers": [self.issuer]}
            )

        self.assertEqual(self.run_probe(handler).status, "fail")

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


class ScorecardFactTests(unittest.TestCase):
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
    def test_oauth_egress_is_scoped_to_conformance_jobs(self):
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
    def test_job_template_passes_oauth_url_as_data(self):
        name = "mcp-conformance-eval"
        directory = ROOT / "task" / name
        task = yaml.safe_load((directory / f"{name}.yaml").read_text())
        prepare = next(step["script"] for step in task["spec"]["steps"] if step["name"] == "prepare-job")
        url = 'https://mcp.example.test/mcp?arg="x"&price=$5'
        issuer = "https://issuer.example.test"
        with TemporaryDirectory() as reports:
            subprocess.run(
                ["bash", "-s"],
                input=prepare.replace("$(workspaces.reports.path)", reports),
                env={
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
                    "OAUTH_METADATA_ORIGIN_PARAM": "",
                },
                capture_output=True,
                text=True,
                check=True,
            )
            output = Path(reports)
            rendered = (output / "conformance-eval-job.yaml").read_text()
            container = yaml.safe_load(rendered)["spec"]["template"]["spec"]["containers"][0]
            (script,) = container["args"]
            self.assertEqual(container["env"], [{"name": "HOME", "value": "/tmp"}])

            python = output / "python"
            python.write_text('#!/bin/bash\nprintf \'%s\\0\' "$@" > "$PROBE_ARGS"\n')
            python.chmod(0o755)
            captured = output / "probe-args"
            script = script.replace("$$", "$").replace('REPORTS_DIR="/tmp/reports"', 'REPORTS_DIR="$PWD/reports"')
            subprocess.run(
                [*container["command"], script],
                cwd=output,
                env={**os.environ, "PATH": f"{output}:{os.environ['PATH']}", "PROBE_ARGS": str(captured)},
                capture_output=True,
                check=True,
            )
            self.assertEqual(
                captured.read_text().split("\0")[-7:-1],
                [
                    "--oauth-resource-url",
                    url,
                    "--oauth-expected-issuer",
                    issuer,
                    "--oauth-metadata-origin",
                    "",
                ],
            )


if __name__ == "__main__":
    unittest.main()
