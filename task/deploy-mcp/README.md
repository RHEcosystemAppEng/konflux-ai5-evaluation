# deploy-mcp task

Deploys an MCP server into an ephemeral namespace on the target cluster
using a Helm chart and test values. The MCP server source repository must
be pre-cloned into the workspace at the `repo-subdir` location (default
`mcp-server-repo`). Copies required
image pull and credential Secrets from the pipeline namespace to the
ephemeral namespace before deployment.

Charts must not enable `hostNetwork`, define NetworkPolicies, ClusterRoles or
ClusterRoleBindings, or set the reserved `abevalflow/role` label. The Task
checks rendered manifests before installation. Helm hooks and CRD installation
are disabled to prevent bypassing that check.
Resources with a top-level `items` array must use a Kubernetes List kind.
Each item must declare its `kind` and `apiVersion`.
The guard rejects YAML merge keys (`<<`) and binary tags (`!!binary`).
Namespaced resources must target the evaluation namespace. Omit
`metadata.namespace` to use Helm's deployment namespace.
The deployment image must include Python with PyYAML and the executable guard
at `/opt/deploy_mcp/scripts/policy_guard.py`.

Chart Roles and RoleBindings must stay within the evaluation namespace. A binding
can grant a Role defined by the chart to a ServiceAccount created by the chart.
Roles can read ConfigMaps and get specific MCP Secrets listed in `credentials-secrets`.
When a chart uses RBAC, the target deploy account needs to manage Roles and
RoleBindings in the evaluation namespace and hold the permissions those Roles grant.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| namespace-name | Ephemeral namespace to deploy into | | true |
| component-image | Built container image from Konflux Snapshot | | true |
| mcp-eval-image | MCP eval image with Helm and pipeline tooling | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| repo-subdir | Subdirectory in workspace for the cloned MCP server repo | `mcp-server-repo` | false |
| service-name | K8s Service name for the deployed MCP server | `mcp-server` | false |
| service-port | Port the MCP server listens on | `8080` | false |
| helm-chart-path | Path to Helm chart in the MCP server repo | `chart` | false |
| values-test-path | Path to test values file | `values-test.yaml` | false |
| image-helm-key | Helm value key for image repository | `image.repository` | false |
| image-ref-helm-key | Helm value key for image ref | `image.ref` | false |
| image-pull-secret-helm-key | Helm value key for image pull secret name | `imagePullSecrets[0].name` | false |
| image-pull-secret | Image pull Secret name | `image-pull-secret` | false |
| credentials-secrets | Comma-separated Secret names to copy to ephemeral namespace | `""` | false |

## Results

| name | description |
|---|---|
| mcp-url | Internal service URL of the deployed MCP server. |
| release-name | Helm release name. |

## Workspaces

| name | description |
|---|---|
| source | Contains the pre-cloned MCP server repo at `repo-subdir` (default `mcp-server-repo`). |
| target-kubeconfig | Kubeconfig for the target cluster. |

## Secrets

Secrets are read from the **Konflux pipeline namespace** (where the
Tekton task pod runs) and copied to the ephemeral namespace on the
target test cluster.

| Secret (param) | Source | Purpose |
|---|---|---|
| `image-pull-secret` (default `image-pull-secret`) | Konflux pipeline namespace | Image pull credentials for the MCP server container image. |
| `credentials-secrets` (comma-separated) | Konflux pipeline namespace | Additional credential Secrets (e.g. backend API keys) needed by the MCP server at runtime. |

## Trusted Artifacts variant

A generated OCI Trusted Artifacts variant (`deploy-mcp-oci-ta`) is
available. It replaces the `source` workspace with a `SOURCE_ARTIFACT`
parameter, pulling the source from OCI instead of a PVC.  Use this
variant in pipelines where a TA-aware git-clone task produces source as
a Trusted Artifact.

## Usage

### Workspace-based (base task)

```yaml
- name: deploy-mcp
  runAfter: [create-namespace]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: deploy-mcp
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/deploy-mcp:0.1.0@sha256:280465d8a908a0e04c94a573d05e08e8dbe636db0af6a9293c3b1e3910422a3e"
    - name: kind
      value: task
  params:
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  - name: component-image
    value: $(tasks.parse-snapshot.results.component-image)
  workspaces:
  - name: source
    workspace: shared-workspace
  - name: target-kubeconfig
    workspace: target-kubeconfig
```

### Trusted Artifacts (oci-ta variant)

```yaml
- name: deploy-mcp
  runAfter: [create-namespace]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: deploy-mcp-oci-ta
    - name: bundle
      value: "quay.io/ecosystem-appeng/konflux-skill-evaluation/deploy-mcp-oci-ta:0.1.0"
    - name: kind
      value: task
  params:
  - name: SOURCE_ARTIFACT
    value: $(tasks.git-clone.results.SOURCE_ARTIFACT)
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  - name: component-image
    value: $(tasks.parse-snapshot.results.component-image)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```
