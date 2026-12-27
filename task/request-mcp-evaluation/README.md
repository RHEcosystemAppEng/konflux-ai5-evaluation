# request-mcp-evaluation task

Runs the MCP evaluators against the MCP server you deployed in the run
namespace, and brings their results back to your pipeline. The MCP evaluators
run on the target cluster, in the `mcp-eval-runner` namespace that the target
cluster maintainers own. Your pipeline never sees the evaluation credentials.
The task:

1. Creates a PipelineRun of the `runner-pipeline` Pipeline in
   `runner-namespace` with your target-cluster kubeconfig. It is named
   `mcp-eval-<pipeline-run-uid>` and labeled
   `abevalflow/server=<component-name>` and
   `abevalflow/server-pipeline-run-uid=<pipeline-run-uid>`, and it gets only
   the service, source, `pipeline-run-uid` and `has-mcpchecker-label` parameters of
   this task. The objects of the evaluation on the target cluster carry the
   same two labels, so the target cluster maintainers can find them by your
   PipelineRun's UID.
2. Checks the PipelineRun's `Succeeded` condition every
   `poll-interval-seconds` until it is `True` or `False`. The runner
   PipelineRun has its own timeouts (3h), so it always ends. The task polls
   with `get` because `oc wait` would need `list` and `watch` on PipelineRuns,
   which would show other owners' runs.
3. If the evaluation succeeded, unpacks the `facts/` and `reports/` that the
   MCP evaluators returned (ConfigMap `mcp-eval-results` in
   `server-namespace`) into the `reports` workspace. A failed evaluation
   returns no results.
4. If the evaluation failed, prints the runner's failure message and the
   last 50 log lines of each failed task of the runner PipelineRun, then
   fails. A run that hit the runner's timeout counts as failed.

The target cluster only accepts the request if `component-name` matches your
server's ServiceAccount. Otherwise `oc create` fails and the task prints the
reason, for example
`component-name must be the server named by your ServiceAccount`.

The task does not cancel the evaluation. If your pipeline stops and the
server namespace is deleted, the evaluation fails quickly.

Set the pipeline task's `timeout` longer than the runner's 3h pipeline
timeout, otherwise Tekton stops the task first and you lose the results.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server name; must match your server's ServiceAccount on the target cluster | | true |
| server-namespace | Namespace where the MCP server is deployed for this run | | true |
| pipeline-run-uid | UID of this PipelineRun; names the evaluation request and labels its objects (`abevalflow/server-pipeline-run-uid`); lowercase DNS label, at most 54 characters | | true |
| service-name | MCP server Service name in the server namespace | `mcp-server` | false |
| service-port | MCP server Service port | `8080` | false |
| mcp-path | HTTP path of the MCP endpoint | `/mcp` | false |
| mcp-endpoints | Your endpoint Secret. Its optional `openapi-endpoints` key (comma-separated `IPv4:port`) lists the external addresses the OpenAPI MCP evaluator may reach, and its optional `openapi-url` key is the URL of the OpenAPI spec to check; the task passes both to the evaluation request | `mcp-endpoints` | false |
| SOURCE_ARTIFACT | Trusted Artifact of the MCP server source (the result of the source clone task) | | true |
| poll-interval-seconds | Seconds between status checks | `15` | false |
| mcp-eval-image | MCP evaluation image that holds the PipelineRun template | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| pipelinerun-template | Relative path to the runner PipelineRun template (from task directory) | `templates/request-mcp-evaluation-pipelinerun.yaml` | false |
| image-pull-secret | Name of the Secret with a `.dockerconfigjson` key that can pull `SOURCE_ARTIFACT` | `image-pull-secret` | false |
| has-mcpchecker-label | `"true"` to also run the LLM-driven behavioral MCP evaluator; pass whether the repository has the `mcpchecker` label | `"false"` | false |
| runner-namespace | Namespace of the MCP evaluation runner on the target cluster | `mcp-eval-runner` | false |
| runner-pipeline | Name of the MCP evaluation runner Pipeline | `mcp-eval-runner` | false |

## Workspaces

| name | description |
|---|---|
| reports | Receives `facts/` and `reports/` from the MCP evaluators. |
| target-kubeconfig | Kubeconfig for the target cluster. Must contain a file named `kubeconfig`. |

## Usage

```yaml
- name: request-mcp-evaluation
  runAfter:
  - deploy-mcp
  timeout: 3h30m
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: request-mcp-evaluation
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/request-mcp-evaluation:0.1.0"
    - name: kind
      value: task
  params:
  - name: component-name
    value: $(tasks.parse-snapshot.results.component-name)
  - name: server-namespace
    value: $(tasks.create-namespace.results.namespace-name)
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: SOURCE_ARTIFACT
    value: $(tasks.clone-repository.results.SOURCE_ARTIFACT)
  - name: has-mcpchecker-label
    value: $(tasks.check-pr-label.results.has-label)
  workspaces:
  - name: reports
    workspace: mcp-eval
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
