# MCP evaluation: maintainer guide

This guide is for the maintainers of the shared **target test cluster** used
by the MCP server evaluation pipelines, who onboard MCP servers to it. Pipeline users follow the
[user guide](mcp-evaluation-usage.md).

## Contents

1. [Architecture](#architecture)
2. [Target cluster setup](#target-cluster-setup)
3. [Onboarding an MCP server](#onboarding-an-mcp-server)
4. [Operations](#operations)

## Architecture

```mermaid
flowchart LR
  subgraph konflux["Konflux tenant namespace of the MCP server"]
    pr["PipelineRun<br/>(evaluation tasks)"]
    kc[/"Secret<br/>mcp-eval-target-kubeconfig"/]
    ips[/"Secret<br/>image-pull-secret"/]
    git[/"Secret<br/>git-secret"/]
  end

  subgraph target["Target test cluster (shared)"]
    subgraph def["namespace: default"]
      sa["ServiceAccount<br/>mcp-eval-pipeline-sa"]
      creds[/"Secrets<br/>mcp-eval-llm-agent<br/>mcp-eval-llm-judge<br/>mcp-eval-compass<br/>mcp-eval-ca"/]
    end
    subgraph run["namespace: mcp-eval-#lt;pipelinerun-name#gt; (per run)"]
      mcp["Deployed MCP server"]
      jobs["Evaluation Jobs"]
    end
  end

  kc -.-> pr
  ips -.-> pr
  git -.-> pr
  pr -- "authenticates as" --> sa
  sa -- "creates, deploys into,<br/>tears down" --> run
  creds -- "copied at run time" --> run
  jobs -- "evaluate" --> mcp

  classDef konfluxNode fill:#1b3a24,stroke:#4caf50,color:#e8f5e9
  classDef defaultNode fill:#13314f,stroke:#42a5f5,color:#e3f2fd
  classDef runNode fill:#4a2a0f,stroke:#ffa726,color:#fff3e0
  class pr,kc,ips,git konfluxNode
  class sa,creds defaultNode
  class mcp,jobs runNode

  style konflux fill:#102016,stroke:#4caf50,stroke-width:2px,color:#a5d6a7
  style target fill:#161b22,stroke:#78909c,stroke-width:2px,color:#cfd8dc
  style def fill:#0d1f33,stroke:#42a5f5,color:#90caf9
  style run fill:#2b1a0a,stroke:#ffa726,color:#ffcc80
  linkStyle default stroke:#90a4ae,color:#cfd8dc
```

- Pipeline tasks run in the MCP server's Konflux tenant namespace and reach the target
  cluster with the kubeconfig Secret.
- Each run gets its own namespace `mcp-eval-<pipelinerun-name>`, labeled
  `abevalflow/type=mcp-eval`, removed by `teardown-namespace` on finish.
  Admission policies restrict the pipeline ServiceAccount to namespaces with the
  `mcp-eval-` name prefix, and limit its RoleBindings to the access role, bound
  to itself, inside those namespaces.
- LLM and Compass credentials are stored only on the target cluster. The
  tasks copy them from `default` into the per-run namespace at run time.

## Target cluster setup

Perform this setup once, as a cluster-admin on the target cluster. The
namespaced resources (ServiceAccount, Role, RoleBinding, Secrets) are created in
the `default` namespace; ClusterRoles and ClusterRoleBindings are cluster-wide.

> Keep the resource names as written below. The `create-namespace` task refers
> to the ClusterRole `mcp-eval-ephemeral-access-cr` by name and, by default, binds
> it to the ServiceAccount `mcp-eval-pipeline-sa` (changeable with its
> `pipeline-sa-name` param).

### 1. ServiceAccount

```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: mcp-eval-pipeline-sa
  namespace: default
  labels:
    app.kubernetes.io/name: mcp-eval
```

### 2. RBAC: namespace management

Lets the pipeline create and delete the per-run `mcp-eval-*` namespaces and
bind the access role inside them.

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: mcp-eval-namespace-manager-cr
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
- apiGroups: ["", "project.openshift.io"]
  resources: [projects, namespaces]
  verbs: [get, list, create, delete]
- apiGroups: [rbac.authorization.k8s.io]
  resources: [rolebindings]
  verbs: [get, create]
- apiGroups: [rbac.authorization.k8s.io]
  resourceNames: [mcp-eval-ephemeral-access-cr]
  resources: [clusterroles]
  verbs: [bind]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: mcp-eval-namespace-manager-crb
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: mcp-eval-namespace-manager-cr
subjects:
- kind: ServiceAccount
  name: mcp-eval-pipeline-sa
  namespace: default
```

#### Restrict the ServiceAccount to `mcp-eval-*` namespaces

RBAC cannot match a name prefix, so the role above lets the ServiceAccount
create and delete *any* namespace. The prefix check in `teardown-namespace` runs
on the client and does not stop someone who holds the kubeconfig from running
`oc delete namespace` directly. Close the gap with a
`ValidatingAdmissionPolicy` that rejects namespace creation and deletion by this
ServiceAccount unless the namespace name starts with `mcp-eval-`. Requests from
other users, such as cluster-admins, are not affected. The policy needs
Kubernetes 1.30+ or OpenShift 4.17+.

```yaml
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: mcp-eval-namespace-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
    - apiGroups: [""]
      apiVersions: [v1]
      operations: [CREATE, DELETE]
      resources: [namespaces]
  matchConditions:
  - name: only-mcp-eval-sa
    expression: >-
      request.userInfo.username ==
      "system:serviceaccount:default:mcp-eval-pipeline-sa"
  validations:
  - expression: >-
      (request.operation == "DELETE" ? oldObject : object)
        .metadata.name.startsWith("mcp-eval-")
    message: "mcp-eval-pipeline-sa may only create or delete mcp-eval-* namespaces"
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: mcp-eval-namespace-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  policyName: mcp-eval-namespace-guard
  validationActions: [Deny]
```

Verify it as the ServiceAccount (both commands must be denied or fail
the policy; the namespace names are examples):

```bash
TOKEN=$(oc create token mcp-eval-pipeline-sa -n default)
oc --token="$TOKEN" create namespace not-an-eval-ns     # denied by the policy
oc --token="$TOKEN" delete namespace kube-public        # denied by the policy
```

#### Restrict the ServiceAccount's RoleBindings

The ClusterRole above also lets the ServiceAccount create RoleBindings in every
namespace and bind `mcp-eval-ephemeral-access-cr` (Secret and workload access)
with them. Without a further check it could grant itself that access in
`kube-system` or in another team's namespace. A second policy limits RoleBinding
creation to what `create-namespace` does: bind the access ClusterRole to the
pipeline ServiceAccount, inside an `mcp-eval-*` namespace.

```yaml
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: mcp-eval-rolebinding-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
    - apiGroups: [rbac.authorization.k8s.io]
      apiVersions: [v1]
      operations: [CREATE, UPDATE]
      resources: [rolebindings]
  matchConditions:
  - name: only-mcp-eval-sa
    expression: >-
      request.userInfo.username ==
      "system:serviceaccount:default:mcp-eval-pipeline-sa"
  validations:
  - expression: request.namespace.startsWith("mcp-eval-")
    message: "mcp-eval-pipeline-sa may only create RoleBindings in mcp-eval-* namespaces"
  - expression: >-
      object.roleRef.kind == "ClusterRole" &&
      object.roleRef.name == "mcp-eval-ephemeral-access-cr"
    message: "mcp-eval-pipeline-sa may only bind the ClusterRole mcp-eval-ephemeral-access-cr"
  - expression: >-
      object.subjects.size() == 1 &&
      object.subjects[0].kind == "ServiceAccount" &&
      object.subjects[0].name == "mcp-eval-pipeline-sa" &&
      object.subjects[0].namespace == "default"
    message: "mcp-eval-pipeline-sa may only bind the role to itself"
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: mcp-eval-rolebinding-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  policyName: mcp-eval-rolebinding-guard
  validationActions: [Deny]
```

Verify it as the ServiceAccount (the RoleBinding is denied by the policy):

```bash
TOKEN=$(oc create token mcp-eval-pipeline-sa -n default)
oc --token="$TOKEN" create rolebinding probe -n kube-system \
  --clusterrole=mcp-eval-ephemeral-access-cr \
  --serviceaccount=default:mcp-eval-pipeline-sa           # denied by the policy
```

### 3. RBAC: access inside each per-run namespace

`create-namespace` binds this ClusterRole to the pipeline ServiceAccount, with
a RoleBinding, in every per-run namespace.

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: mcp-eval-ephemeral-access-cr
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
- apiGroups: [""]
  resources: [pods, services, configmaps, serviceaccounts, persistentvolumeclaims]
  verbs: [get, list, watch, create, update, patch, delete]
- apiGroups: [""]
  resources: [secrets]
  verbs: [get, list, create, update, patch, delete]
- apiGroups: [apps]
  resources: [deployments, statefulsets, replicasets]
  verbs: [get, list, watch, create, update, patch, delete]
- apiGroups: [batch]
  resources: [jobs]
  verbs: [get, list, create, delete]
- apiGroups: [networking.k8s.io]
  resources: [networkpolicies]
  verbs: [get, list, create, update, patch, delete]
- apiGroups: [""]
  resources: [resourcequotas, limitranges]
  verbs: [get, list, create, update, patch, delete]
- apiGroups: [""]
  resources: [pods/log, events]
  verbs: [get, list]
- apiGroups: [""]
  resources: [pods/exec]
  verbs: [create]
```

### 4. RBAC: read the evaluation Secrets

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: mcp-eval-secret-r
  namespace: default
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
- apiGroups: [""]
  resourceNames:
  - mcp-eval-llm-agent
  - mcp-eval-llm-judge
  - mcp-eval-compass
  - mcp-eval-ca
  resources: [secrets]
  verbs: [get]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: mcp-eval-secret-rb
  namespace: default
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: mcp-eval-secret-r
subjects:
- kind: ServiceAccount
  name: mcp-eval-pipeline-sa
  namespace: default
```

### 5. Secrets

| Secret | Keys | Required | Used by |
|--------|------|----------|---------|
| `mcp-eval-llm-agent` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name` | For behavioral eval | LLM that runs the evaluation scenarios (fill only the active provider) |
| `mcp-eval-llm-judge` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name` | For behavioral eval | LLM that judges the scenario results. Currently only `model-name` is used; the API keys and base URLs are inherited from the agent Secret |
| `mcp-eval-compass` | `api-key`, `compass-url`, `entity-ref` | For Compass publishing | Compass access for publishing results |
| `mcp-eval-ca` | `ca.crt` | Optional | Private CA for internal endpoints; otherwise system CAs are used |

#### Example: create the Secrets

```bash
oc create secret generic mcp-eval-llm-agent --namespace=default \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<model>'

oc create secret generic mcp-eval-llm-judge --namespace=default \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<judge-model>'

oc create secret generic mcp-eval-compass --namespace=default \
  --from-literal=api-key='<compass-api-key>' \
  --from-literal=compass-url='<compass-soundcheck-url>' \
  --from-literal=entity-ref='<entity-ref>'

oc create secret generic mcp-eval-ca --namespace=default \
  --from-file=ca.crt=<path-to-ca-certificate>
```

## Onboarding an MCP server

For each MCP server:

1. **Create a kubeconfig** that authenticates as `mcp-eval-pipeline-sa`.
   Use a long-lived ServiceAccount token Secret, one per MCP server. A token from
   `oc create token` expires and would break the MCP server's pipelines.

   Log in to the target cluster as cluster-admin and set the variables at the
   top of the snippet:
   - `SERVER`: the MCP server name, used to name its token Secret and kubeconfig file.
   - `API_URL`: the target cluster API URL (`oc whoami --show-server`).

   ```bash
   SERVER=<mcp-server-name>
   API_URL=<target-api-url>
   CLUSTER_NAME=mcp-eval-target
   KC=mcp-eval-${SERVER}.kubeconfig

   oc apply -f - <<EOF
   apiVersion: v1
   kind: Secret
   metadata:
     name: mcp-eval-pipeline-sa-token-${SERVER}
     namespace: default
     annotations:
       kubernetes.io/service-account.name: mcp-eval-pipeline-sa
   type: kubernetes.io/service-account-token
   EOF

   # Wait until the token is filled in
   until TOKEN=$(oc get secret mcp-eval-pipeline-sa-token-${SERVER} -n default \
     -o jsonpath='{.data.token}' | base64 -d) && [ -n "$TOKEN" ]; do sleep 1; done

   # Save the cluster CA certificate
   oc get secret mcp-eval-pipeline-sa-token-${SERVER} -n default \
     -o jsonpath='{.data.ca\.crt}' | base64 -d > ca.crt

   oc config --kubeconfig="$KC" set-cluster "$CLUSTER_NAME" --server="$API_URL" \
     --certificate-authority=ca.crt --embed-certs=true
   oc config --kubeconfig="$KC" set-credentials mcp-eval-pipeline-sa --token="$TOKEN"
   oc config --kubeconfig="$KC" set-context "$CLUSTER_NAME" --cluster="$CLUSTER_NAME" \
     --user=mcp-eval-pipeline-sa --namespace=default
   oc config --kubeconfig="$KC" use-context "$CLUSTER_NAME"

   oc --kubeconfig="$KC" auth can-i create namespaces   # must print "yes"
   ```

   The snippet creates two files in your current directory: `ca.crt` and
   `mcp-eval-<mcp-server-name>.kubeconfig`. The CA is embedded in the
   kubeconfig, so you can delete `ca.crt`.

2. **Hand the kubeconfig to the MCP server owners.** They store it as the Secret
   `mcp-eval-target-kubeconfig` in their Konflux tenant namespace, as
   described in the user guide.
3. **Point the owners to the
   [user guide prerequisites](mcp-evaluation-usage.md#prerequisites)** for
   everything else they must set up.

## Operations

### Find or remove leftover namespaces

`teardown-namespace` runs in the `finally` block, but a cancelled or crashed
PipelineRun can leave a namespace behind. Per-run namespaces are labeled:

```bash
oc get namespaces -l abevalflow/type=mcp-eval
oc delete namespace <mcp-eval-...>
```

`teardown-namespace` itself refuses to delete anything outside the
`mcp-eval-*` prefix.

### Rotate a credential

Replace the Secret in `default` (`oc create secret ... --dry-run=client -o yaml | oc apply -f -`).
Per-run namespaces copy credentials at run time, so the next run picks up the
new value; no pipeline change is needed. To rotate an MCP server kubeconfig,
delete its `mcp-eval-pipeline-sa-token-<mcp-server-name>` Secret (this revokes the token),
repeat [onboarding](#onboarding-an-mcp-server) step 1, and have the owners update
`mcp-eval-target-kubeconfig`.

### Publish a new task version

Each task is published as a versioned bundle at
`quay.io/ecosystem-appeng/konflux-skill-evaluation/<task>:<version>`, which is
what MCP server pipelines reference in their `.tekton/*.yaml` files. After
publishing a new version, MCP server owners update the tag there. Existing pipelines keep using the version
they reference.

If a new version changes the target cluster resources the tasks rely on (for
example a renamed ClusterRole or ServiceAccount), create the new resources on
the target cluster **before** announcing the version, and keep the old ones
until no pipeline uses the previous version.
