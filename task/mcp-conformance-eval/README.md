# mcp-conformance-eval task

Black-box deterministic conformance probe against a deployed MCP server.
No LLM. Probes the server over Streamable HTTP for protocol, schema, and
HTTP conformance using a three-state model (pass/fail/not_evaluated). Runs
probes as a Kubernetes Job on the target cluster.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | MCP eval image with probe dependencies | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| namespace-name | Ephemeral namespace where MCP server is deployed | | true |
| service-name | K8s Service name of deployed MCP server | `mcp-server` | false |
| service-port | Port MCP server listens on | `8080` | false |
| timeout | Per-request HTTP timeout (seconds) | `30` | false |
| job-timeout | Timeout for probe Job (seconds) | `300` | false |
| openapi-url | Explicit OpenAPI contract URL | `""` | false |
| oauth-resource-url | Canonical HTTPS MCP endpoint for the OAuth probe | `""` | false |
| oauth-expected-issuer | Non-default authorization server issuer configured on the test deployment | `""` | false |
| oauth-metadata-origin | Additional trusted HTTPS origin for metadata hosted separately | `""` | false |
| tool-check-secret | Component-specific Secret with the `cases.yaml` tool check fixture | `""` | false |
| secrets-namespace | Namespace on the target cluster containing the fixture Secret | `default` | false |
| mcp-path | URL path suffix for MCP Streamable HTTP endpoint | `/mcp` | false |
| job-template | Relative path to the Kubernetes Job template (from task directory) | `templates/mcp-conformance-eval-job.yaml` | false |
| pipeline-run-id | Pipeline run ID for unique job naming; task run UID used if empty | `""` | false |

The tool annotation accuracy check requires explicit boolean `readOnlyHint` and
`destructiveHint` values for every tool. The probe uses `destructiveHint` when
evaluating tools that can modify state.

## Results

| name | description |
|---|---|
| report-path | Workspace-relative path to the conformance evaluation summary JSON (`reports/conformance-eval-summary.json`). |

## Workspaces

| name | description |
|---|---|
| reports | Persistent workspace for report and result output. |
| target-kubeconfig | Kubeconfig for the target cluster where the MCP server is deployed. |

## Usage

```yaml
- name: mcp-conformance-eval
  runAfter: [wait-ready]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: mcp-conformance-eval
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-conformance-eval:0.1.0@sha256:edd24539f1a7879e6c46826a8b12f53db8ab682f484e34075f99c5cb4c76a43b"
    - name: kind
      value: task
  params:
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  workspaces:
  - name: reports
    workspace: shared-workspace
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
