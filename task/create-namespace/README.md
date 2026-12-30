# create-namespace task

Creates a fresh ephemeral namespace on the remote target cluster. The target cluster is chosen and managed
by the MCP server owner; the ServiceAccount of the kubeconfig must already
have the permissions the evaluation needs inside the namespaces it creates,
and network isolation is the owner's concern, so no RoleBindings or
NetworkPolicies are created. Intended to be cleaned up by
[teardown-namespace](../teardown-namespace/README.md) in the pipeline's
`finally` block.

> **Note:** the namespace is named `mcp-eval-<random suffix>`,
> so each attempt gets a unique name.

## Prerequisites

The MCP server owner chooses the target cluster and provides its kubeconfig.
Store the kubeconfig as the Secret `mcp-eval-<mcp-server-name>-kubeconfig`
(key `kubeconfig`) in your Konflux tenant namespace and mount it as the
`target-kubeconfig` workspace. The ServiceAccount in the kubeconfig needs the
permissions described in the MCP evaluation usage guide.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| pipeline-run-uid | PipelineRun UID, recorded in the `ai5-evaluation/run-uid` label; falls back to the TaskRun UID if empty | `""` | false |

## Results

| name | description |
|---|---|
| namespace-name | Name of the created ephemeral namespace. |

## Workspaces

| name | description |
|---|---|
| target-kubeconfig | Kubeconfig for the target cluster. |

## Usage

For local testing, install the updated Task YAML directly. Before bundle-based
use, the normal release process must publish the revised bundles and refresh
the digest pins in the usage examples.

```yaml
- name: create-namespace
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: create-namespace
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/create-namespace:0.1.0@sha256:90fc1b01099a02d0b1c0ca01b92bbd9b1261cca5c8a8312c16694c3dda977a66"
    - name: kind
      value: task
  params:
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
