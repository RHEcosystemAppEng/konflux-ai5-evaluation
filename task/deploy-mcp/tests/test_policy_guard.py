"""Exercise the chart guard without installing any of the test resources."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import yaml


GUARD = Path(os.environ.get(
    "POLICY_GUARD", Path(__file__).resolve().parents[1] / "scripts" / "policy_guard.py"
))


class PolicyGuardTests(unittest.TestCase):
    def run_guard(self, resource):
        return subprocess.run(
            [sys.executable, str(GUARD)],
            input=resource if isinstance(resource, str) else json.dumps(resource),
            text=True,
            capture_output=True,
            env={**os.environ, "NAMESPACE": "mcp-eval-test", "CREDENTIALS_SECRETS": ""},
            timeout=10,
        )

    def assert_rejected(self, resource, reason):
        result = self.run_guard(resource)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Unsafe MCP chart: {reason}", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_rejects_items_on_a_non_list_resource(self):
        self.assert_rejected(
            {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "fixture"}, "items": []},
            "a resource with a top-level items array must use a List kind",
        )

    def test_rejects_list_items_missing_explicit_type(self):
        self.assert_rejected(
            {
                "apiVersion": "v1",
                "kind": "ConfigMapList",
                "items": [{"metadata": {"name": "fixture"}}],
            },
            "List items must declare kind and apiVersion",
        )

    def test_rejects_yaml_merge_keys(self):
        self.assert_rejected(
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: fixture}\n"
            "data: {<<: {title: default}}\n",
            "chart must not use YAML merge keys",
        )

    def test_rejects_yaml_binary_tags(self):
        for data in ("{label: !!binary dGl0bGU=}", "{!!binary dGl0bGU=: label}"):
            with self.subTest(data=data):
                self.assert_rejected(
                    "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: fixture}\n"
                    f"data: {data}\n",
                    "chart must not use YAML binary tags",
                )

    def test_rejects_resources_outside_evaluation_namespace(self):
        resource = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "fixture", "namespace": "other-namespace"},
        }
        for document in (resource, {"apiVersion": "v1", "kind": "List", "items": [resource]}):
            with self.subTest(kind=document["kind"]):
                self.assert_rejected(document, "chart resources must use the evaluation namespace")

    def test_labels_pods_in_valid_lists(self):
        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "fixture"},
            "spec": {"containers": [{"name": "fixture", "image": "busybox"}]},
        }
        for kind in ("List", "PodList"):
            with self.subTest(kind=kind):
                result = self.run_guard({"apiVersion": "v1", "kind": kind, "items": [pod]})
                self.assertEqual(result.returncode, 0, result.stderr)
                labels = yaml.safe_load(result.stdout)["items"][0]["metadata"]["labels"]
                self.assertEqual(labels["abevalflow/mcp-server"], "true")

    def test_rejects_reserved_labels(self):
        for label in ("abevalflow/mcp-server", "abevalflow/mcp-client", "abevalflow/llm-access"):
            with self.subTest(label=label):
                self.assert_rejected(
                    {"apiVersion": "v1", "kind": "Pod", "metadata": {"labels": {label: "true"}}},
                    "chart must not set reserved abevalflow/ labels",
                )

    def test_rejects_host_network(self):
        self.assert_rejected(
            {"apiVersion": "v1", "kind": "Pod", "spec": {"hostNetwork": True}},
            "chart Pods must not use hostNetwork",
        )

    def test_rejects_non_boolean_host_network(self):
        for value in ('"false"', "0", "y", "Y"):
            with self.subTest(value=value):
                self.assert_rejected(
                    f"apiVersion: v1\nkind: Pod\nspec: {{hostNetwork: {value}}}\n",
                    "chart Pods must not use hostNetwork",
                )

    def test_accepts_disabled_host_network(self):
        for spec in ({}, {"hostNetwork": None}, {"hostNetwork": False}):
            with self.subTest(spec=spec):
                result = self.run_guard({"apiVersion": "v1", "kind": "Pod", "spec": spec})
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_rejects_host_network_in_rollout_template(self):
        self.assert_rejected(
            {
                "apiVersion": "argoproj.io/v1alpha1",
                "kind": "Rollout",
                "spec": {"template": {"spec": {"hostNetwork": True}}},
            },
            "chart Pods must not use hostNetwork",
        )

    def test_rejects_write_permissions_in_a_chart_role(self):
        self.assert_rejected(
            {
                "apiVersion": "rbac.authorization.k8s.io/v1",
                "kind": "Role",
                "metadata": {"name": "fixture"},
                "rules": [{"apiGroups": [""], "resources": ["configmaps"], "verbs": ["update"]}],
            },
            "chart Roles may only grant read access",
        )


if __name__ == "__main__":
    unittest.main()
