# collect-mcp-eval-results task

Collects and returns MCP evaluation results. Run it in the runner Pipeline's
`finally`, so it runs whether the MCP evaluators passed or failed. The task
writes the `mcp-eval-results` ConfigMap in the server namespace. It:

1. If `pipeline-status` is `Succeeded` or `Completed`, packs `facts/` and
   `reports/` from the `data` workspace into a gzipped tar archive. Nothing
   else from the workspace is included. It creates ConfigMap `mcp-eval-results` in
   `server-namespace`, with the archive in `binaryData` key `results.tar.gz` and
   the labels `abevalflow/run=<runner-pipeline-run-uid>`,
   `abevalflow/server=<component-name>` and
   `abevalflow/server-pipeline-run-uid=<server-pipeline-run-uid>`. If the run did
   not succeed, nothing is returned.
2. Deletes the Jobs, ConfigMaps and NetworkPolicies labeled
   `abevalflow/run=<runner-pipeline-run-uid>` in the runner namespace (the TaskRun's
   namespace), and nothing else. The server labels are never used to select.
   This always runs.

Both steps run even if the other fails, and a final step fails the task if
either did. A failed MCP evaluator does not fail this task, and its partial results are
not returned; the runner
PipelineRun fails because of the evaluator's own task, and the owner's
`request-mcp-evaluation` reads that task's log.

The task uses the TaskRun's in-cluster ServiceAccount. It needs `create` on ConfigMaps in server namespaces, and
in the runner namespace `list` and `delete` on Jobs, ConfigMaps and
NetworkPolicies.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| server-namespace | Namespace where the MCP server is deployed for this run; validated by `prepare-mcp-eval-run` | | true |
| runner-pipeline-run-uid | Run identifier (the runner PipelineRun UID) | | true |
| pipeline-status | Status of the Pipeline's tasks; pass `$(tasks.status)` | | true |
| component-name | MCP server name, set as the `abevalflow/server` label on `mcp-eval-results` | | true |
| server-pipeline-run-uid | UID of the MCP owner's PipelineRun that requested this run, set as the `abevalflow/server-pipeline-run-uid` label on `mcp-eval-results` | | true |

## Workspaces

| name | description |
|---|---|
| data | Shared run workspace. `facts/` and `reports/` are returned. |

## Usage

```yaml
finally:
- name: collect-mcp-eval-results
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: collect-mcp-eval-results
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/collect-mcp-eval-results:0.1.0"
    - name: kind
      value: task
  params:
  - name: server-namespace
    value: $(params.server-namespace)
  - name: runner-pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: pipeline-status
    value: $(tasks.status)
  - name: component-name
    value: $(params.component-name)
  - name: server-pipeline-run-uid
    value: $(params.pipeline-run-uid)
  workspaces:
  - name: data
    workspace: shared-workspace
```
