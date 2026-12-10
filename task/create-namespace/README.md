# create-namespace task

Creates a fresh ephemeral namespace on the remote target cluster, labeled
`abevalflow/server=<component-name>`, and grants the ServiceAccount
`mcp-eval-<component-name>-sa` access to it via a RoleBinding. Intended to be
cleaned up by [teardown-namespace](../teardown-namespace/README.md) in the
pipeline's `finally` block.

> **Note:** the namespace is named `mcp-eval-<run-uid>-<random suffix>`,
> so each attempt gets a unique name.

## Prerequisites

The MCP server must be onboarded to the target cluster by its maintainers, who
provide a kubeconfig for it. Store the kubeconfig as the Secret
`mcp-eval-target-kubeconfig` (key `kubeconfig`) in your Konflux tenant namespace
and mount it as the `target-kubeconfig` workspace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server (Konflux component) name. Recorded in the `abevalflow/server` label and used for the default ServiceAccount name | | true |
| pipeline-run-uid | PipelineRun UID, used in the namespace name and the `abevalflow/run-uid` label; falls back to the TaskRun UID if empty | `""` | false |
| backend-endpoints | Retained for compatibility, not used | `""` | false |
| pipeline-sa-name | ServiceAccount name to grant access in the ephemeral namespace | `""` (uses `mcp-eval-<component-name>-sa`) | false |
| pipeline-sa-namespace | Namespace of that ServiceAccount | `mcp-eval` | false |

## Results

| name | description |
|---|---|
| namespace-name | Name of the created ephemeral namespace. |

## Workspaces

| name | description |
|---|---|
| target-kubeconfig | Kubeconfig for the target cluster. |

## Usage

```yaml
- name: create-namespace
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: create-namespace
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/create-namespace:0.1.0@sha256:e13fe13e07c8cef435949f929de28478848ad2a9bae4c8ad77e527142625fc9e"
    - name: kind
      value: task
  params:
  - name: component-name
    value: $(tasks.parse-snapshot.results.component-name)
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
