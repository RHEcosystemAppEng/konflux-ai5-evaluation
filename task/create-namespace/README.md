# create-namespace task

Creates a fresh ephemeral namespace on the remote target cluster, labeled
`abevalflow/server=<component-name>`, grants the ServiceAccount
`mcp-eval-<component-name>-sa` access to it via a RoleBinding, and grants the
runner's `mcp-eval-runner-sa` (in `runner-namespace`) `get` on the Secret
named by the `image-pull-secret` param in the namespace via a Role and
RoleBinding (`mcp-eval-runner-secret-read`), so the MCP evaluators can pull
the source artifact with the owner's registry credentials. Installs
default-deny ingress and egress NetworkPolicies in the namespace before
deployment. Intended to be cleaned up by
[teardown-namespace](../teardown-namespace/README.md) in the pipeline's
`finally` block.

> **Note:** the namespace is named `mcp-eval-<run-uid>-<random suffix>`,
> so each attempt gets a unique name.

## Prerequisites

The MCP server must be onboarded to the target cluster by its maintainers, who
provide a kubeconfig for it. Store the kubeconfig as the Secret
`mcp-eval-<mcp-server-name>-kubeconfig` (key `kubeconfig`)
and mount it as the `target-kubeconfig` workspace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server name. Recorded in the `abevalflow/server` label and used for the default ServiceAccount name | | true |
| pipeline-run-uid | PipelineRun UID, used in the namespace name and the `abevalflow/run-uid` label; falls back to the TaskRun UID if empty | `""` | false |
| mcp-endpoints | MCP owner's endpoint Secret, with optional `backend-endpoints` key listing the external addresses the MCP server may reach | `mcp-endpoints` | false |
| runner-namespace | Namespace on the target cluster where the MCP evaluators run | `mcp-eval-runner` | false |
| image-pull-secret | Name of the image pull Secret in your Konflux tenant namespace; the runner's ServiceAccount may read exactly this Secret in the ephemeral namespace. Pass the same name to deploy-mcp and request-mcp-evaluation | `image-pull-secret` | false |
| service-port | MCP server port the MCP evaluators may connect to; match deploy-mcp | `8080` | false |
| dns-namespace | Namespace of the cluster DNS resolver | `openshift-dns` | false |
| dns-port | UDP/TCP DNS endpoint port, after Service translation | `5353` | false |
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

## Network access

The namespace denies all traffic by default, then allows only what the
evaluation needs:

- Your MCP server (chart pods) may connect to DNS, other chart pods and your
  declared backend endpoints.
- Chart pods can connect to each other on any port. Besides that, incoming
  connections are allowed only from the MCP evaluators in `runner-namespace`
  to the chart pods, on `service-port`.
- Other pods in the namespace may only use DNS.

The MCP evaluators do not run in this namespace. Their network access,
including your `openapi-endpoints`, is set up where they run (see
[request-mcp-evaluation](../request-mcp-evaluation/README.md)).

Declare the services your MCP server calls in the `backend-endpoints` key of
the `mcp-endpoints` Secret: a
comma-separated list of `IPv4:port` pairs (TCP), for example
`192.0.2.10:443,192.0.2.11:8443`.

Limitations:

- Only literal IPv4 addresses and TCP ports. Resolve hostnames before the run;
  the addresses must stay valid for the whole run. Your code can still use
  hostnames.
- Endpoints must be outside the cluster. Pods cannot reach other namespaces
  or the cluster nodes, including the cluster API.
- Pods cannot use host networking.
- A missing or empty list allows no external access. An invalid entry in the
  list fails the task.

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
  - name: component-name
    value: $(tasks.parse-snapshot.results.component-name)
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
