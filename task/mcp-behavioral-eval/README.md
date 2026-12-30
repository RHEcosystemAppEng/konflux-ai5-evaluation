# mcp-behavioral-eval task

LLM-driven behavioral evaluation using mcpchecker against a deployed MCP
server. Runs as a Kubernetes Job on the target cluster. Tests tool
correctness, edge-case handling, and sensitive data redaction using
configurable task suites.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| namespace-name | Ephemeral namespace where MCP server is deployed | | true |
| service-name | K8s Service name of deployed MCP server | `mcp-server` | false |
| service-port | Port MCP server listens on | `8080` | false |
| job-timeout | Timeout for mcpchecker Job (seconds) | `7200` | false |
| llm-secret | MCP owner's LLM Secret in the Konflux TaskRun namespace, copied into the ephemeral namespace | `mcp-eval-llm` | false |
| mcp-eval-image | MCP eval image with mcpchecker and pipeline code | `quay.io/ecosystem-appeng/konflux-skill-evaluation/ai5-evaluation-mcp-eval:0.1` | false |
| mcp-path | URL path suffix for MCP Streamable HTTP endpoint | `/mcp` | false |
| job-template | Relative path to the Kubernetes Job template (from task directory) | `templates/mcp-behavioral-eval-job.yaml` | false |
| suites-dir | Relative path to the mcpchecker task suites directory (from task directory) | `suites/default` | false |
| pipeline-run-id | Pipeline run ID for provenance tracking and unique job naming | `""` | false |
| component-name | MCP server name being evaluated | | true |

## Results

| name | description |
|---|---|
| report-path | Workspace-relative path to the generated reports directory. |

## Workspaces

| name | description |
|---|---|
| reports | Persistent workspace for report and result output. |
| target-kubeconfig | Kubeconfig for the target cluster where the MCP server is deployed. |

## Secrets

The LLM Secret is provided by the MCP server owner in the Konflux TaskRun
namespace and copied into the ephemeral evaluation namespace before the
mcpchecker Job starts.

| Secret (param) | Keys | Source | Purpose |
|---|---|---|---|
| `llm-secret` (default `mcp-eval-llm`) | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url` (fill only the active provider), required `agent-model-name` (agent) and `judge-model-name` (judge), optional `ca.crt` | Konflux TaskRun namespace | LLM credentials for mcpchecker (agent and judge). `ca.crt` is mounted into the mcpchecker trust store for internal LLM endpoints (TLS uses default system CAs when absent). |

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
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  - name: pipeline-run-id
    value: $(context.pipelineRun.name)
  - name: component-name
    value: $(tasks.parse-snapshot.results.component-name)
  workspaces:
  - name: reports
    workspace: shared-workspace
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
