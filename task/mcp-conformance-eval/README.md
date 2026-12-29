# mcp-conformance-eval task

Black-box deterministic conformance probe against a deployed MCP server.
No LLM. Probes the server over Streamable HTTP for protocol, schema, and
HTTP conformance using a three-state model (pass/fail/not_evaluated).

The probe runs as a Job in the TaskRun's own namespace and reaches the MCP
Service in `server-namespace` at
`http://<service-name>.<server-namespace>.svc:<service-port><mcp-path>`. The Job
is created with `oc create` and a generated name (`mcp-conformance-eval-<suffix>`),
which the task uses to follow it and read its logs. The
probe pod runs as the namespace's `default` ServiceAccount and carries the labels `abevalflow/runner-eval=true`, `abevalflow/run=<runner-pipeline-run-uid>`,
`abevalflow/server=<component-name>`,
`abevalflow/server-pipeline-run-uid=<server-pipeline-run-uid>`,
`abevalflow/mcp-client=true`, and `abevalflow/openapi-access=true`. The Job
carries the first four labels too.

`oc` uses the TaskRun's in-cluster ServiceAccount, which needs to create Jobs and read pods and pod
logs in its own namespace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | MCP eval image with probe dependencies | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| server-namespace | Ephemeral namespace where the MCP server is deployed | | true |
| service-name | K8s Service name of deployed MCP server | `mcp-server` | false |
| service-port | Port MCP server listens on | `8080` | false |
| timeout | Per-request HTTP timeout (seconds) | `30` | false |
| job-timeout | Timeout for probe Job (seconds) | `300` | false |
| openapi-url | Explicit OpenAPI contract URL | `""` | false |
| mcp-path | URL path suffix for MCP Streamable HTTP endpoint | `/mcp` | false |
| runner-pipeline-run-uid | Run identifier set as the `abevalflow/run` label on the probe Job and pod; lowercase DNS label, at most 63 characters | | true |
| component-name | MCP server name, set as the `abevalflow/server` label on the probe Job and pod; lowercase DNS label, at most 63 characters | | true |
| server-pipeline-run-uid | UID of the MCP owner's PipelineRun that requested the evaluation, set as the `abevalflow/server-pipeline-run-uid` label on the probe Job and pod; lowercase DNS label, at most 63 characters | | true |
| job-template | Relative path to the Kubernetes Job template (from task directory) | `templates/mcp-conformance-eval-job.yaml` | false |

## Results

| name | description |
|---|---|
| report-path | Workspace-relative path to the conformance evaluation summary JSON (`reports/conformance-eval-summary.json`). |

## Workspaces

| name | description |
|---|---|
| reports | Persistent workspace for report and result output. |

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
  - name: server-namespace
    value: $(params.server-namespace)
  - name: runner-pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: component-name
    value: $(params.component-name)
  - name: server-pipeline-run-uid
    value: $(params.pipeline-run-uid)
  workspaces:
  - name: reports
    workspace: shared-workspace
```
