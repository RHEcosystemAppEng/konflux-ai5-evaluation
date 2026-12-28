# create-namespace task

Creates a fresh ephemeral namespace on the remote target cluster, labeled
`abevalflow/server=<component-name>`, and grants the ServiceAccount
`mcp-eval-<component-name>-sa` access to it via a RoleBinding. Installs
default-deny ingress and egress NetworkPolicies in the namespace before
deployment. Intended to be cleaned up by
[teardown-namespace](../teardown-namespace/README.md) in the pipeline's
`finally` block.

> **Note:** the namespace is named `mcp-eval-<run-uid>-<random suffix>`,
> so each attempt gets a unique name.

## Prerequisites

The MCP server must be onboarded to the target cluster by its maintainers, who
provide a kubeconfig for it. Store the kubeconfig as the Secret
`mcp-eval-<mcp-server-name>-kubeconfig` (key `kubeconfig`) in your Konflux tenant namespace
and mount it as the `target-kubeconfig` workspace.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server name. Recorded in the `abevalflow/server` label and used for the default ServiceAccount name | | true |
| pipeline-run-uid | PipelineRun UID, used in the namespace name and the `abevalflow/run-uid` label; falls back to the TaskRun UID if empty | `""` | false |
| mcp-endpoints | MCP owner's endpoint Secret in the Konflux TaskRun namespace | `mcp-endpoints` | false |
| llm-agent-secret | Maintainer's LLM agent Secret on the target cluster. Empty skips the lookup. | `mcp-eval-llm-agent` | false |
| llm-judge-secret | Maintainer's LLM judge Secret on the target cluster. Empty skips the lookup. | `mcp-eval-llm-judge` | false |
| compass-secret | Maintainer's Compass Secret on the target cluster. Empty skips the lookup. | `mcp-eval-compass` | false |
| database-secret | Maintainer's DB Secret on the target cluster. Set when using `publish-to-db`. | empty | false |
| secrets-namespace | Namespace containing the maintainer Secrets on the target cluster | `mcp-eval-secrets` | false |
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

| Component | Allowed outgoing traffic, in addition to DNS |
|---|---|
| Your MCP server (chart pods) | Other chart pods and your declared backend endpoints |
| Conformance evaluator (`mcp-conformance-eval`) | The MCP server port and your declared OpenAPI endpoints |
| Behavioral evaluator (`mcp-behavioral-eval`) | The MCP server port and the LLM endpoints |
| Compass publisher (`publish-to-compass`) | The Compass endpoints |
| DB writer (`publish-to-db`) | Declared database endpoints |

When using `publish-to-db`, pass its `database-secret` and `secrets-namespace`
values to this Task. The target credentials need `get` access to that Secret.
It must declare `egress-endpoints` for the DB writer. A configured DB Secret
with no endpoints fails before namespace creation.

Chart pods can connect to each other on any port. Besides that, incoming
connections are allowed only from the MCP evaluators in the same namespace to
the chart pods, on `service-port`.

Declare your endpoints in the `mcp-endpoints` Secret in your Konflux tenant
namespace:

- `backend-endpoints`: services your MCP server calls.
- `openapi-endpoints`: only if your OpenAPI spec is hosted outside the MCP
  server.

Each is a comma-separated list of `IPv4:port` pairs (TCP), for example
`192.0.2.10:443,192.0.2.11:8443`.

Limitations:

- Only literal IPv4 addresses and TCP ports. Resolve hostnames before the run;
  the addresses must stay valid for the whole run. Your code can still use
  hostnames.
- Endpoints must be outside the cluster. Pods cannot reach other namespaces
  or the cluster nodes, including the cluster API.
- Pods cannot use host networking.
- A missing or empty list allows no external access.

## Usage

For local testing, install the updated Task YAML directly. Before bundle-based
use, the normal release process must publish the revised bundles and refresh
the digest pins in the usage examples. The pinned bundle in the example below
predates the `database-secret` parameter.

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
