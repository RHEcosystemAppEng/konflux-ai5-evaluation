# mcp-conformance-eval task

Black-box deterministic conformance probe against a deployed MCP server.
No LLM. Probes the server over Streamable HTTP for protocol, schema, and
HTTP conformance using a three-state model (pass/fail/not_evaluated). Runs
probes as a Kubernetes Job on the target cluster.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | MCP eval image with probe dependencies | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1.1` | false |
| namespace-name | Ephemeral namespace where MCP server is deployed | | true |
| service-name | K8s Service name of deployed MCP server | `mcp-server` | false |
| service-port | Port MCP server listens on | `8080` | false |
| timeout | Per-request HTTP timeout (seconds) | `30` | false |
| job-timeout | Timeout for probe Job (seconds) | `300` | false |
| openapi-url | Explicit OpenAPI contract URL | `""` | false |
| mcp-path | URL path suffix for MCP Streamable HTTP endpoint | `/mcp` | false |
| job-template | Relative path to the Kubernetes Job template (from task directory) | `templates/mcp-conformance-eval-job.yaml` | false |
| pipeline-run-id | Pipeline run ID for unique job naming; task run UID used if empty | `""` | false |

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

Pin the Task bundle and the MCP evaluation image that contains the updated
probe Job template and the six direct checks.

```yaml
- name: mcp-conformance-eval
  runAfter: [wait-ready]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: mcp-conformance-eval
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-conformance-eval:0.1.0@sha256:<task-bundle-digest>"
    - name: kind
      value: task
  params:
  - name: mcp-eval-image
    value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval@sha256:<mcp-image-digest>"
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  workspaces:
  - name: reports
    workspace: shared-workspace
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
