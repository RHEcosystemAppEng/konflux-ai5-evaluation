# mcp-behavioral-eval task

LLM-driven behavioral evaluation using mcpchecker against a deployed MCP
server. Tests tool correctness, edge-case handling, and sensitive data
redaction using configurable task suites.

mcpchecker runs as a Job in the TaskRun's own namespace and reaches the MCP Service in `server-namespace` at
`http://<service-name>.<server-namespace>.svc:<service-port><mcp-path>`. The Job
is created with `oc create` and a generated name (`mcp-behavioral-eval-<suffix>`),
which the task uses to follow it and read its logs. The
mcpchecker pod runs as the namespace's `default` ServiceAccount and carries the labels `abevalflow/runner-eval=true`,
`abevalflow/run=<runner-pipeline-run-uid>`, `abevalflow/server=<component-name>`,
`abevalflow/server-pipeline-run-uid=<server-pipeline-run-uid>`,
`abevalflow/mcp-client=true`, and `abevalflow/llm-access=true`. The Job
carries the first four labels too. The report's provenance records
`server-pipeline-run-uid` as the pipeline run ID.

`oc` uses the TaskRun's in-cluster ServiceAccount, which needs to create
Jobs and read pods and pod logs in its own namespace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| server-namespace | Ephemeral namespace where the MCP server is deployed | | true |
| service-name | K8s Service name of deployed MCP server | `mcp-server` | false |
| service-port | Port MCP server listens on | `8080` | false |
| job-timeout | Timeout for mcpchecker Job (seconds) | `7200` | false |
| llm-agent-secret | Secret name for LLM agent credentials | `mcp-eval-llm-agent` | false |
| llm-judge-secret | Secret name for judge LLM model | `mcp-eval-llm-judge` | false |
| llm-ca-secret | Secret name for CA cert bundle for internal LLM endpoints | `mcp-eval-ca` | false |
| mcp-eval-image | MCP eval image with mcpchecker and pipeline code | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| mcp-path | URL path suffix for MCP Streamable HTTP endpoint | `/mcp` | false |
| job-template | Relative path to the Kubernetes Job template (from task directory) | `templates/mcp-behavioral-eval-job.yaml` | false |
| suites-dir | Relative path to the mcpchecker task suites directory (from task directory) | `suites/default` | false |
| runner-pipeline-run-uid | Run identifier set as the `abevalflow/run` label on the mcpchecker Job and pod; lowercase DNS label, at most 63 characters | | true |
| server-pipeline-run-uid | UID of the MCP owner's PipelineRun that requested the evaluation, set as the `abevalflow/server-pipeline-run-uid` label on the mcpchecker Job and pod and recorded as the pipeline run ID in the report's provenance; lowercase DNS label, at most 63 characters | | true |
| component-name | MCP server name being evaluated, set as the `abevalflow/server` label on the mcpchecker Job and pod; lowercase DNS label, at most 63 characters | | true |

## Results

| name | description |
|---|---|
| report-path | Workspace-relative path to the generated reports directory. |

## Workspaces

| name | description |
|---|---|
| reports | Persistent workspace for report and result output. |

## Secrets

| Secret (param) | Keys | Purpose |
|---|---|---|
| `llm-agent-secret` (default `mcp-eval-llm-agent`) | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name` | LLM agent credentials for mcpchecker. |
| `llm-judge-secret` (default `mcp-eval-llm-judge`) | `model-name` | Judge LLM model name. |
| `llm-ca-secret` (default `mcp-eval-ca`) | `ca.crt` | CA certificate bundle for internal LLM endpoints. |

## Usage

```yaml
- name: mcp-behavioral-eval
  runAfter: [mcp-conformance-eval]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: mcp-behavioral-eval
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-behavioral-eval:0.1.0@sha256:db4f648fc7a2e26605b9faa1521c7c7917efbe211c6bc33d08807ff94a908113"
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
