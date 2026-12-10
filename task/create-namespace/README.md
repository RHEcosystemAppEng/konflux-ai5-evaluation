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
`mcp-eval-target-kubeconfig` (key `kubeconfig`) in your Konflux tenant namespace
and mount it as the `target-kubeconfig` workspace.

Target cluster maintainers install the
[host-network admission policy](../../docs/examples/mcp-eval-host-network-policy.yaml)
once per target cluster. It denies host networking for Pods in namespaces
labeled `abevalflow/type=mcp-eval`.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| component-name | MCP server (Konflux component) name. Recorded in the `abevalflow/server` label and used for the default ServiceAccount name | | true |
| pipeline-run-uid | PipelineRun UID, used in the namespace name and the `abevalflow/run-uid` label; falls back to the TaskRun UID if empty | `""` | false |
| mcp-endpoints | MCP owner's endpoint Secret in the Konflux TaskRun namespace | `mcp-endpoints` | false |
| llm-agent-secret | Maintainer's LLM agent Secret on the target cluster. Empty skips the lookup. | `mcp-eval-llm-agent` | false |
| llm-judge-secret | Maintainer's LLM judge Secret on the target cluster. Empty skips the lookup. | `mcp-eval-llm-judge` | false |
| compass-secret | Maintainer's Compass Secret on the target cluster. Empty skips the lookup. | `mcp-eval-compass` | false |
| secrets-namespace | Namespace containing the maintainer Secrets on the target cluster | `default` | false |
| service-port | MCP pod port allowed from evaluator Jobs; match deploy-mcp | `8080` | false |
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

The MCP owner sets `backend-endpoints` and, if needed, `openapi-endpoints`
in the `mcp-endpoints` Secret in the Konflux PipelineRun namespace.
Set `openapi-endpoints` only for a spec hosted outside the MCP Service.
The evaluator-to-MCP rule already covers a spec served through that Service.

Target cluster maintainers declare `egress-endpoints` in the
`mcp-eval-llm-agent`, `mcp-eval-llm-judge`, and `mcp-eval-compass` Secrets.
The Task reads these keys using `target-kubeconfig`, whose identity needs
`get` access to those Secrets. Both LLM lists apply to the behavioral Job.
Leave the judge's list empty while MCPChecker uses the provider URLs from the
agent Secret for both models. The judge Secret supplies the judge's model name.
Set `llm-agent-secret`, `llm-judge-secret`, `compass-secret`, and
`secrets-namespace` in the maintained Pipeline to match the Job Tasks when
overriding their defaults.

Endpoint lists use comma-separated literal IPv4:port pairs (TCP), for example
`192.0.2.10:443,192.0.2.11:8443`. The owner of each list resolves hostnames
using the target cluster's DNS before the run. Addresses and ports must match
the destination after Service translation and stay valid for the run. Missing
or empty lists add no external access. Job URLs can keep hostnames for DNS and TLS.
DNS is allowed separately over UDP and TCP.

| Pods | Allowed outgoing traffic beyond DNS |
|---|---|
| MCP/chart pods | Declared sandbox backends only |
| Conformance Job pods | MCP port, declared Compass and external OpenAPI endpoints |
| Behavioral Job pods | MCP port and declared LLM endpoints |
| Publisher Job pods | Declared Compass endpoints only |

Ingress is an explicit pipeline choice beyond the ADR's egress requirement:
only same-namespace conformance and behavioral pods may initiate connections
to MCP/chart pods on `service-port`. Other new application connections are
denied. Replies and node-originated probes follow Kubernetes NetworkPolicy
semantics.

A CNI that enforces NetworkPolicy is required. DNS defaults match OpenShift;
for Kind, set `dns-namespace` to `kube-system` and `dns-port` to `53`.

The target credentials need permission to manage NetworkPolicies in the
created namespace. Install the updated namespace, deployment, conformance,
behavioral, and publishing Task definitions together: the Job Tasks apply
the pod labels selected by these policies.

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
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/create-namespace:0.1.0@sha256:e13fe13e07c8cef435949f929de28478848ad2a9bae4c8ad77e527142625fc9e"
    - name: kind
      value: task
  params:
  - name: component-name
    value: $(tasks.parse-snapshot.results.component-name)
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: mcp-endpoints
    value: mcp-endpoints
  - name: service-port
    value: $(params.SERVICE_PORT)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```

When adopting this Task version, replace the consumer Pipeline's
`backend-endpoints` Task parameter with the `mcp-endpoints` reference above.

Namespace teardown removes all policies with the namespace.
