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
    pr["PipelineRun<br/>(owner tasks)"]
    kc[/"Secret<br/>mcp-eval-#lt;mcp-server-name#gt;-kubeconfig"/]
    ips[/"Secret<br/>image-pull-secret"/]
    git[/"Secret<br/>git-secret"/]
  end

  subgraph target["Target test cluster (shared)"]
    subgraph ids["namespace: mcp-eval"]
      sa["ServiceAccount per server<br/>mcp-eval-#lt;server#gt;-sa"]
    end
    subgraph runner["namespace: mcp-eval-runner"]
      rpr["Runner PipelineRun<br/>mcp-eval-#lt;pipeline-run-uid#gt;"]
      creds[/"Secrets<br/>mcp-eval-llm-agent<br/>mcp-eval-llm-judge<br/>mcp-eval-compass<br/>mcp-eval-ca"/]
      jobs["Evaluator Jobs"]
    end
    subgraph run["namespace: mcp-eval-#lt;run#gt; (per run)"]
      mcp["Deployed MCP server"]
      res[/"ConfigMap<br/>mcp-eval-results"/]
    end
  end

  kc -.-> pr
  ips -.-> pr
  git -.-> pr
  pr -- "authenticates as<br/>its own ServiceAccount" --> sa
  sa -- "creates, deploys into,<br/>tears down its own runs" --> run
  sa -- "creates and reads<br/>its runner PipelineRun" --> rpr
  rpr -- "runs" --> jobs
  creds -- "mounted only into<br/>evaluator Jobs" --> jobs
  jobs -- "evaluate" --> mcp
  rpr -- "writes results" --> res

  classDef konfluxNode fill:#1b3a24,stroke:#4caf50,color:#e8f5e9
  classDef defaultNode fill:#13314f,stroke:#42a5f5,color:#e3f2fd
  classDef runNode fill:#4a2a0f,stroke:#ffa726,color:#fff3e0
  class pr,kc,ips,git konfluxNode
  class sa,rpr,creds,jobs defaultNode
  class mcp,res runNode

  style konflux fill:#102016,stroke:#4caf50,stroke-width:2px,color:#a5d6a7
  style target fill:#161b22,stroke:#78909c,stroke-width:2px,color:#cfd8dc
  style ids fill:#0d1f33,stroke:#42a5f5,color:#90caf9
  style runner fill:#0d1f33,stroke:#42a5f5,color:#90caf9
  style run fill:#2b1a0a,stroke:#ffa726,color:#ffcc80
  linkStyle default stroke:#90a4ae,color:#cfd8dc
```

- Pipeline tasks run in the MCP server's Konflux tenant namespace and reach the target
  cluster with the kubeconfig Secret. The owner's pipeline runs
  `create-namespace`, `deploy-mcp`, `check-pr-label`,
  `request-mcp-evaluation`, `publish-to-oci` and, in `finally`,
  `teardown-namespace`.
- Each MCP server authenticates as its own ServiceAccount in the namespace
  `mcp-eval`. Every ServiceAccount there is in the built-in group
  `system:serviceaccounts:mcp-eval`, which the one-time RBAC below binds to, so
  onboarding a server adds no RBAC.
- Each run gets its own fresh namespace, labeled `abevalflow/type=mcp-eval` and
  `abevalflow/server=<server>`, removed by `teardown-namespace` on finish. The
  server's ServiceAccount `mcp-eval-<server>-sa` and the namespace label name the
  same component; that match is what the admission policies enforce. A
  ServiceAccount can create namespaces only with its own `<server>` in the label,
  delete only namespaces labeled with it, and create RoleBindings
  only inside them. One server cannot read or change another server's
  runs.
- The MCP evaluators do not run on the owner's identity. `request-mcp-evaluation`
  creates a PipelineRun of the maintainer-owned `mcp-eval-runner` Pipeline in
  the `mcp-eval-runner` namespace, and the admission policy
  `mcp-eval-pipelinerun-guard` allows only that Pipeline, for the caller's own
  server, with a fixed set of parameters. The runner checks that the run
  namespace belongs to the server, waits for the MCP server, runs the MCP
  evaluators as Jobs in `mcp-eval-runner`, publishes the facts to Compass,
  writes `facts/` and `reports/` back to the ConfigMap `mcp-eval-results` in
  the server namespace and deletes the run's Jobs and NetworkPolicies.
  `request-mcp-evaluation` then unpacks the results for `publish-to-oci`. See
  [Install the runner](#4-install-the-runner).
- Server namespaces cannot reach the rest of the cluster, and all traffic is
  denied by default; `create-namespace` opens only what the MCP server needs.
  The evaluator pods in `mcp-eval-runner` are isolated the same way and can
  reach only their own run's MCP server and the endpoints their Secrets list.
  See [Network isolation](#6-network-isolation).
- LLM and Compass credentials are stored only in `mcp-eval-runner` on the
  target cluster. Server ServiceAccounts cannot read Secrets or create pods
  there, and no copy ever lands in a server namespace. Only the evaluator Jobs
  that need a Secret mount it. Their pods run as the namespace's `default`
  ServiceAccount, which has no permissions there.

## Target cluster setup

Perform this setup once, as a cluster-admin on the target cluster. The
per-server ServiceAccounts live in `mcp-eval`; the runner Pipeline, its
ServiceAccount and the shared Secrets live in `mcp-eval-runner`; ClusterRoles,
ClusterRoleBindings and admission policies are cluster-wide. Nothing here
changes when you onboard a server.

> Keep the resource names as written below. The `create-namespace` task refers
> to the ClusterRole `mcp-eval-ephemeral-access-cr` by name and binds it to the
> server's ServiceAccount in `mcp-eval`, and `request-mcp-evaluation` creates
> its PipelineRuns of the `mcp-eval-runner` Pipeline in the `mcp-eval-runner`
> namespace by default.

### 1. Namespace for the server ServiceAccounts

Every ServiceAccount created in this namespace is a member of the group
`system:serviceaccounts:mcp-eval`, which the RBAC below grants permissions to. Only cluster-admins should be able to create ServiceAccounts here,
because that is what grants access.

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: mcp-eval
  labels:
    app.kubernetes.io/name: mcp-eval
```

### 2. RBAC: namespace management

Lets the server ServiceAccounts create and delete per-run `mcp-eval-*`
namespaces and bind the access role inside them.

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: mcp-eval-namespace-manager-cr
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
- apiGroups: [""]
  resources: [namespaces]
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
- kind: Group
  apiGroup: rbac.authorization.k8s.io
  name: system:serviceaccounts:mcp-eval
```

#### Confine each ServiceAccount to its own namespaces

RBAC cannot match a name prefix or an owner, so the roles above let every server
ServiceAccount create, list and delete *any* namespace, and create RoleBindings
in any namespace. The prefix check in `teardown-namespace` runs on the client and
does not stop someone who holds the kubeconfig from running `oc delete namespace`
directly. Two `ValidatingAdmissionPolicy` resources close the gap. They apply
only to requests from ServiceAccounts in `mcp-eval`, so cluster-admins and other
users are not affected. They derive the server name from the caller's username
(`system:serviceaccount:mcp-eval:mcp-eval-<server>-sa`), so one policy covers
every server, and they reject any other ServiceAccount in `mcp-eval`, such as
`default`. They need Kubernetes 1.30+ or OpenShift 4.17+.

The first policy lets a ServiceAccount create a namespace only if its name starts
with `mcp-eval-` and it carries the labels `abevalflow/server=<server>` and
`abevalflow/type=mcp-eval`. The second label is what the
[network isolation policies](#6-network-isolation) select on, so it cannot be left
out. It lets the ServiceAccount delete a namespace only if it has the same name
prefix and labels. The labels are trustworthy because this policy requires them
at creation and the ServiceAccount cannot edit them afterwards.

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
  - name: only-server-service-accounts
    expression: request.userInfo.username.startsWith("system:serviceaccount:mcp-eval:")
  variables:
  - name: saName
    expression: request.userInfo.username.replace("system:serviceaccount:mcp-eval:", "")
  - name: server
    expression: >-
      variables.saName.matches("^mcp-eval-.+-sa$")
        ? variables.saName.substring(9, variables.saName.size() - 3) : ""
  # The namespace being created, or the one being deleted
  - name: ns
    expression: 'request.operation == "CREATE" ? object : oldObject'
  validations:
  - expression: variables.server != ""
    message: "only ServiceAccounts named mcp-eval-<server>-sa may manage evaluation namespaces"
  - expression: variables.ns.metadata.name.startsWith("mcp-eval-")
    message: "a server ServiceAccount may only create or delete namespaces named mcp-eval-*"
  - expression: >-
      has(variables.ns.metadata.labels) &&
      "abevalflow/server" in variables.ns.metadata.labels &&
      variables.ns.metadata.labels["abevalflow/server"] == variables.server
    message: "a server ServiceAccount may only create or delete namespaces labeled abevalflow/server=<server>"
  - expression: >-
      has(variables.ns.metadata.labels) &&
      "abevalflow/type" in variables.ns.metadata.labels &&
      variables.ns.metadata.labels["abevalflow/type"] == "mcp-eval"
    message: "a server ServiceAccount may only create or delete namespaces labeled abevalflow/type=mcp-eval"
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

The second policy limits RoleBindings to namespaces the server owns, and to
three kinds: `create-namespace` binding `mcp-eval-ephemeral-access-cr` to the
server's own ServiceAccount, `create-namespace` binding the
`mcp-eval-runner-secret-read` Role to the runner's ServiceAccount, and charts
binding their own Role to ServiceAccounts in the same namespace. Without it a ServiceAccount could grant
itself Secret and workload access in `kube-system` or in another server's run
namespace.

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
      operations: [CREATE]
      resources: [rolebindings]
  matchConditions:
  - name: only-server-service-accounts
    expression: request.userInfo.username.startsWith("system:serviceaccount:mcp-eval:")
  variables:
  - name: saName
    expression: request.userInfo.username.replace("system:serviceaccount:mcp-eval:", "")
  - name: server
    expression: >-
      variables.saName.matches("^mcp-eval-.+-sa$")
        ? variables.saName.substring(9, variables.saName.size() - 3) : ""
  - name: namespaceOwner
    expression: >-
      has(namespaceObject.metadata.labels) &&
      "abevalflow/server" in namespaceObject.metadata.labels
        ? namespaceObject.metadata.labels["abevalflow/server"] : ""
  validations:
  - expression: variables.server != ""
    message: "only ServiceAccounts named mcp-eval-<server>-sa may manage evaluation namespaces"
  - expression: >-
      variables.namespaceOwner == variables.server &&
      request.namespace.startsWith("mcp-eval-") &&
      has(namespaceObject.metadata.labels) &&
      "abevalflow/type" in namespaceObject.metadata.labels &&
      namespaceObject.metadata.labels["abevalflow/type"] == "mcp-eval"
    message: "a server ServiceAccount may only create RoleBindings in server namespaces it owns"
  - expression: >-
      (object.roleRef.kind == "ClusterRole" &&
        object.roleRef.name == "mcp-eval-ephemeral-access-cr" &&
        has(object.subjects) && object.subjects.size() == 1 &&
        object.subjects[0].kind == "ServiceAccount" &&
        object.subjects[0].name == variables.saName &&
        object.subjects[0].namespace == "mcp-eval") ||
      (object.roleRef.kind == "Role" &&
        has(object.subjects) && object.subjects.size() > 0 &&
        object.subjects.all(s, s.kind == "ServiceAccount" &&
          (!has(s.namespace) || s.namespace == request.namespace))) ||
      (object.roleRef.kind == "Role" &&
        object.roleRef.name == "mcp-eval-runner-secret-read" &&
        has(object.subjects) && object.subjects.size() == 1 &&
        object.subjects[0].kind == "ServiceAccount" &&
        object.subjects[0].name == "mcp-eval-runner-sa" &&
        object.subjects[0].namespace == "mcp-eval-runner")
    message: >-
      a server ServiceAccount may only bind mcp-eval-ephemeral-access-cr to
      itself, or a Role to ServiceAccounts in the same namespace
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

### 3. RBAC: access inside each server namespace

`create-namespace` binds this ClusterRole to the server's own ServiceAccount, with
a RoleBinding, in every server namespace. No other server's ServiceAccount is
bound there, so a server namespace is reachable only by its owner.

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
- apiGroups: [rbac.authorization.k8s.io]
  resources: [roles]
  verbs: [get, create]
- apiGroups: [networking.k8s.io]
  resources: [networkpolicies]
  verbs: [get, list, create]
- apiGroups: [""]
  resources: [resourcequotas, limitranges]
  verbs: [get, list, create, update, patch, delete]
- apiGroups: [""]
  resources: [pods/log, events]
  verbs: [get, list]
```

The role has no `pods/exec`.

### 4. Install the runner

The MCP evaluators run in the `mcp-eval-runner` namespace, as the Tekton
Pipeline `mcp-eval-runner`. Server ServiceAccounts can only create a
PipelineRun of it, and read the one they created.

#### Prerequisites

1. **OpenShift Pipelines** installed on the target cluster.
2. **Default PipelineRun timeout of 180 minutes or more.**
   `request-mcp-evaluation` sets explicit timeouts (`pipeline: 3h`,
   `tasks: 2h45m`, `finally: 15m`), but the cluster default applies when the
   guard's defaulting webhook overrides the value. Keep the default at least
   as long as the guard's cap (3h).

   ```bash
   oc patch tektonconfig config --type=merge \
     -p '{"spec":{"pipeline":{"default-timeout-minutes":180}}}'
   ```

3. **A PipelineRun pruner for `mcp-eval-runner`.** The ResourceQuota counts
   finished PipelineRuns until they are pruned. Keep finished runs long enough
   for `request-mcp-evaluation` to read their status (it checks every 15
   seconds), for example one hour:

   ```bash
   oc annotate namespace mcp-eval-runner --overwrite \
     operator.tekton.dev/prune.resources=pipelinerun \
     operator.tekton.dev/prune.strategy=keep-since \
     operator.tekton.dev/prune.keep-since=60
   ```

   Run this after the namespace exists (the next step creates it). The
   TektonConfig `pruner` must be enabled for the annotations to take effect.
4. **No Tekton `default-pod-template`.** Tekton copies it into every
   PipelineRun's `taskRunTemplate.podTemplate`, which the guard denies, so
   every evaluation request would fail.
5. **No mutating webhooks that add labels or annotations to PipelineRuns.**
   The guard sees the PipelineRun after mutation and allows only the
   `abevalflow/server` and `abevalflow/server-pipeline-run-uid` labels and no
   annotations.

#### Apply the manifests

Apply the manifests in this section in order: namespace and RBAC first, then
the Pipeline, then the admission policies. The Pipeline resolves its tasks
from the published task bundles, so the versions it references must be
published first.

##### Namespace, ServiceAccounts, RBAC and NetworkPolicy

```yaml
# The mcp-eval-runner namespace and its access rules. Maintainers apply it
# once, with the rest of this directory, before any MCP server is onboarded:
#
#   oc apply -k pipelines/mcp-eval-runner
#
# The namespace must never carry the abevalflow/server or abevalflow/type
# labels: the existing guards let server ServiceAccounts delete or bind only
# in mcp-eval-* namespaces labeled with their own server, so without those
# labels owners cannot touch this namespace. The shared Secrets
# (mcp-eval-llm-agent, mcp-eval-llm-judge, mcp-eval-compass, mcp-eval-ca) are
# not part of this file. The evaluator Jobs run as the namespace's default
# ServiceAccount, which has no RoleBindings here.
apiVersion: v1
kind: Namespace
metadata:
  name: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
---
# Runs the runner Pipeline's TaskRuns.
apiVersion: v1
kind: ServiceAccount
metadata:
  name: mcp-eval-runner-sa
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
---
# What mcp-eval-runner-sa may do in the runner namespace: run the evaluator
# Jobs and read their logs, manage the per-run NetworkPolicies
# (prepare-mcp-eval-run), create the facts ConfigMap
# (publish-to-compass), delete the run's objects by the abevalflow/run label
# (collect-mcp-eval-results).
# It has no access to Secrets: the evaluator Jobs mount them.
# oc logs job/<name> lists and watches
# the Job's pods. The mcp-eval-runner-write-guard admission policy limits
# where this ServiceAccount may write ConfigMaps.
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: mcp-eval-runner
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
  - apiGroups: [batch]
    resources: [jobs]
    verbs: [create, get, list, delete]
  - apiGroups: [""]
    resources: [pods, pods/log]
    verbs: [get, list, watch]
  - apiGroups: [""]
    resources: [configmaps]
    verbs: [create, list, delete]
  - apiGroups: [networking.k8s.io]
    resources: [networkpolicies]
    verbs: [create, get, list, delete]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: mcp-eval-runner
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: mcp-eval-runner
subjects:
  - kind: ServiceAccount
    name: mcp-eval-runner-sa
    namespace: mcp-eval-runner
---
# What mcp-eval-runner-sa may do in the mcp-eval-* server namespaces. Run
# namespaces are created per run, so this is a ClusterRole bound cluster-wide;
# it is read-only except for the mcp-eval-results ConfigMap, and it never
# deletes anything:
# - prepare-mcp-eval-run reads the server namespace
# - wait-ready waits for the MCP server's Deployments, StatefulSets and pods
#   (oc rollout status and oc wait need list and watch) and prints events
#   when it times out
# - mcp-static-eval-oci-ta reads the owner's pull Secret: create-namespace
#   grants the runner ServiceAccount get on the Secret named by the
#   owner's image-pull-secret param
#   in the server namespace only (see the mcp-eval-runner-secret-read Role)
# - collect-mcp-eval-results creates mcp-eval-results. RBAC cannot
#   limit create by resourceNames, so create is allowed for any ConfigMap
#   name; get is limited by name. The
#   mcp-eval-runner-write-guard admission policy allows ConfigMap writes
#   outside the runner namespace only for mcp-eval-results in mcp-eval-*
#   namespaces. Read access cannot be narrowed that way; binding this role
#   per server namespace instead of cluster-wide is a follow-up.
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRole
metadata:
  name: mcp-eval-runner-run-access
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
  - apiGroups: [""]
    resources: [namespaces]
    verbs: [get]
  - apiGroups: [""]
    resources: [pods]
    verbs: [get, list, watch]
  - apiGroups: [apps]
    resources: [deployments, statefulsets]
    verbs: [get, list, watch]
  - apiGroups: [""]
    resources: [events]
    verbs: [list]
  - apiGroups: [""]
    resources: [configmaps]
    verbs: [create]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: ClusterRoleBinding
metadata:
  name: mcp-eval-runner-run-access
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: mcp-eval-runner-run-access
subjects:
  - kind: ServiceAccount
    name: mcp-eval-runner-sa
    namespace: mcp-eval-runner
---
# MCP server ServiceAccounts (mcp-eval-<server>-sa in the mcp-eval namespace)
# request evaluations through request-mcp-evaluation: they may create a
# PipelineRun and read the one they created, and read the TaskRuns and pod
# logs of their own run to report a failure. No list, so other servers' runs
# stay hidden behind unguessable names; no Secrets, no pod objects. The
# mcp-eval-pipelinerun-guard admission policy limits what they may create.
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: mcp-eval-runner-requester
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
rules:
  - apiGroups: [tekton.dev]
    resources: [pipelineruns]
    verbs: [create, get]
  # Read by name from the PipelineRun's childReferences; names embed the
  # unguessable PipelineRun name.
  - apiGroups: [tekton.dev]
    resources: [taskruns]
    verbs: [get]
  - apiGroups: [""]
    resources: [pods/log]
    verbs: [get]
---
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: mcp-eval-runner-requester
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: mcp-eval-runner-requester
subjects:
  - apiGroup: rbac.authorization.k8s.io
    kind: Group
    name: system:serviceaccounts:mcp-eval
---
# Caps the total load of concurrent evaluations. Completed PipelineRuns count
# until they are pruned, so configure the Tekton pruner for this namespace.
# Maintainers tune these numbers to the cluster.
apiVersion: v1
kind: ResourceQuota
metadata:
  name: mcp-eval-runner
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  hard:
    count/pipelineruns.tekton.dev: "20"
    pods: "60"
---
# MCP evaluator pods get no network access unless one of the NetworkPolicies
# below allows it: the run's own policies (created by prepare-mcp-eval-run)
# or the two static ones for the LLM and Compass endpoints. The runner's
# own TaskRun pods are not selected, because they need the Kubernetes API.
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: mcp-eval-runner-eval-default-deny
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  podSelector:
    matchLabels:
      abevalflow/runner-eval: "true"
  policyTypes: [Ingress, Egress]
---
# Egress to the LLM endpoints for pods that declare abevalflow/llm-access.
# Every run may reach the same endpoints, so this is set up once. Replace the
# addresses with the agent and judge LLM IPs (TCP, literal IPv4 /32 only).
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: mcp-eval-runner-llm-egress
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  podSelector:
    matchLabels:
      abevalflow/llm-access: "true"
  policyTypes: [Egress]
  egress:
    - to:
        - ipBlock:
            cidr: <llm-ip>/32
      ports:
        - protocol: TCP
          port: <port>
---
# Egress to Compass for pods that declare abevalflow/compass-access.
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: mcp-eval-runner-compass-egress
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  podSelector:
    matchLabels:
      abevalflow/compass-access: "true"
  policyTypes: [Egress]
  egress:
    - to:
        - ipBlock:
            cidr: <compass-ip>/32
      ports:
        - protocol: TCP
          port: <port>
```

##### Runner Pipeline

```yaml
# Maintainer-owned MCP evaluation Pipeline in the mcp-eval-runner namespace.
#
# MCP owners never run this Pipeline directly. Their request-mcp-evaluation
# task creates a PipelineRun of it, and the mcp-eval-pipelinerun-guard
# admission policy allows only this Pipeline, run as mcp-eval-runner-sa,
# with the parameters below and a fresh volume for the data workspace.
# Images, suites, timeouts, Secret names and the Compass settings are fixed
# here or in the tasks; owners cannot change them.
#
# Every run is scoped by this PipelineRun's own UID (runner-pipeline-run-uid): the evaluator
# Jobs, their per-run NetworkPolicies and ConfigMaps carry
# abevalflow/run=<uid>, and collect-mcp-eval-results deletes them in finally.
# The PipelineRun, its TaskRuns and pods, and every Job, pod, ConfigMap and
# NetworkPolicy the tasks create also carry abevalflow/server=<component-name>
# and abevalflow/server-pipeline-run-uid=<pipeline-run-uid>, the UID of the
# owner's Konflux PipelineRun, so
#   oc get pipelineruns,taskruns,jobs,pods,configmaps,networkpolicies \
#     -n mcp-eval-runner -l abevalflow/server-pipeline-run-uid=<uid>
# finds all of them. Those two labels are only for finding objects; nothing
# selects on them. The tasks use the in-cluster mcp-eval-runner-sa.
apiVersion: tekton.dev/v1
kind: Pipeline
metadata:
  name: mcp-eval-runner
  namespace: mcp-eval-runner
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  description: >-
    Runs the MCP evaluators against an MCP server deployed in a server namespace,
    publishes the results to Compass and writes the facts and reports back to
    the server namespace.
  params:
    - name: component-name
      type: string
      description: >-
        MCP server name. The admission policy checks it against the requesting
        ServiceAccount, and prepare-mcp-eval-run checks it against the run
        namespace's abevalflow/server label.
    - name: server-namespace
      type: string
      description: Namespace (mcp-eval-*) where the MCP server is deployed for this run.
    - name: pipeline-run-uid
      type: string
      description: >-
        UID of the MCP owner's Konflux PipelineRun that requested this run. Part
        of this PipelineRun's name, set as the
        abevalflow/server-pipeline-run-uid label on the run's TaskRuns, pods,
        Jobs, ConfigMaps and NetworkPolicies, and recorded as the pipeline run
        ID in report provenance.
    - name: service-name
      type: string
      default: mcp-server
      description: MCP server Service name in the server namespace.
    - name: service-port
      type: string
      default: "8080"
      description: MCP server port.
    - name: mcp-path
      type: string
      default: /mcp
      description: MCP endpoint path on the server.
    - name: openapi-url
      type: string
      default: ""
      description: Optional OpenAPI spec URL for the conformance MCP evaluator.
    - name: openapi-endpoints
      type: string
      default: ""
      description: Comma-separated IPv4:port list the OpenAPI MCP evaluator may reach.
    - name: source-artifact
      type: string
      description: Trusted artifact holding the MCP server source.
    - name: image-pull-secret
      type: string
      default: image-pull-secret
      description: >-
        Name of the pull Secret for the source artifact; the runner can read
        it only under the name create-namespace granted.
    - name: run-behavioral
      type: string
      default: "false"
      description: Run the behavioral MCP evaluator when "true".
  workspaces:
    - name: data
      description: >-
        Run workspace shared by every task: the facts and the reports.
        request-mcp-evaluation binds it to a fresh volumeClaimTemplate.
  tasks:
    - name: prepare-mcp-eval-run
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: prepare-mcp-eval-run
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/prepare-mcp-eval-run:0.1.0
          - name: kind
            value: task
      params:
        - name: component-name
          value: $(params.component-name)
        - name: server-namespace
          value: $(params.server-namespace)
        - name: service-port
          value: $(params.service-port)
        - name: runner-pipeline-run-uid
          value: "$(context.pipelineRun.uid)"
        - name: server-pipeline-run-uid
          value: $(params.pipeline-run-uid)
        - name: openapi-endpoints
          value: $(params.openapi-endpoints)
    - name: wait-ready
      runAfter: [prepare-mcp-eval-run]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: wait-ready
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/wait-ready:0.1.0
          - name: kind
            value: task
      params:
        - name: namespace-name
          value: $(params.server-namespace)
    # Reads the owner's pull Secret into an in-memory volume that only its
    # pull step mounts, then pulls the source artifact with it.
    - name: mcp-static-eval-oci-ta
      runAfter: [wait-ready]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: mcp-static-eval-oci-ta
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-static-eval-oci-ta:0.1.0
          - name: kind
            value: task
      params:
        - name: SOURCE_ARTIFACT
          value: $(params.source-artifact)
        - name: use-pull-secret
          value: "true"
        - name: server-namespace
          value: $(params.server-namespace)
        - name: image-pull-secret
          value: $(params.image-pull-secret)
      workspaces:
        - name: reports
          workspace: data
    - name: mcp-conformance-eval
      runAfter: [mcp-static-eval-oci-ta]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: mcp-conformance-eval
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-conformance-eval:0.1.0
          - name: kind
            value: task
      params:
        - name: server-namespace
          value: $(params.server-namespace)
        - name: service-name
          value: $(params.service-name)
        - name: service-port
          value: $(params.service-port)
        - name: mcp-path
          value: $(params.mcp-path)
        - name: openapi-url
          value: $(params.openapi-url)
        - name: runner-pipeline-run-uid
          value: "$(context.pipelineRun.uid)"
        - name: component-name
          value: $(params.component-name)
        - name: server-pipeline-run-uid
          value: $(params.pipeline-run-uid)
      workspaces:
        - name: reports
          workspace: data
    # Skipped unless the owner asked for it. A task skipped by its own when
    # clause does not skip the tasks after it.
    - name: mcp-behavioral-eval
      runAfter: [mcp-conformance-eval]
      when:
        - input: $(params.run-behavioral)
          operator: in
          values: ["true"]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: mcp-behavioral-eval
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/mcp-behavioral-eval:0.1.0
          - name: kind
            value: task
      params:
        - name: server-namespace
          value: $(params.server-namespace)
        - name: service-name
          value: $(params.service-name)
        - name: service-port
          value: $(params.service-port)
        - name: mcp-path
          value: $(params.mcp-path)
        - name: component-name
          value: $(params.component-name)
        - name: runner-pipeline-run-uid
          value: "$(context.pipelineRun.uid)"
        - name: server-pipeline-run-uid
          value: $(params.pipeline-run-uid)
      workspaces:
        - name: reports
          workspace: data
    - name: generate-compass-facts
      runAfter: [mcp-behavioral-eval]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: generate-compass-facts
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/generate-compass-facts:0.1.0
          - name: kind
            value: task
      params:
        - name: component-name
          value: $(params.component-name)
      workspaces:
        - name: reports
          workspace: data
    # Compass publishing happens on every run; there is no owner switch.
    - name: publish-to-compass
      runAfter: [generate-compass-facts]
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: publish-to-compass
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/publish-to-compass:0.1.0
          - name: kind
            value: task
      params:
        - name: dry-run
          value: "false"
        - name: runner-pipeline-run-uid
          value: "$(context.pipelineRun.uid)"
        - name: component-name
          value: $(params.component-name)
        - name: server-pipeline-run-uid
          value: $(params.pipeline-run-uid)
      workspaces:
        - name: reports
          workspace: data
  finally:
    # Writes the results back to the run
    # namespace and deletes this run's Jobs, ConfigMaps and NetworkPolicies.
    - name: collect-mcp-eval-results
      taskRef:
        resolver: bundles
        params:
          - name: name
            value: collect-mcp-eval-results
          - name: bundle
            value: quay.io/ecosystem-appeng/konflux-skill-evaluation/collect-mcp-eval-results:0.1.0
          - name: kind
            value: task
      params:
        - name: server-namespace
          value: $(params.server-namespace)
        - name: runner-pipeline-run-uid
          value: "$(context.pipelineRun.uid)"
        - name: pipeline-status
          value: $(tasks.status)
        - name: component-name
          value: $(params.component-name)
        - name: server-pipeline-run-uid
          value: $(params.pipeline-run-uid)
      workspaces:
        - name: data
          workspace: data
```

##### PipelineRun guard

```yaml
# Admission policy for evaluation requests in the mcp-eval-runner namespace.
#
# MCP server ServiceAccounts (system:serviceaccount:mcp-eval:mcp-eval-<server>-sa)
# may create PipelineRuns there, through request-mcp-evaluation. This policy
# is the security boundary: a server may only run the maintainer-owned
# mcp-eval-runner Pipeline, as mcp-eval-runner-sa, with the allowed
# parameters, for its own server, on a fresh volume. It denies every UPDATE
# by a server ServiceAccount. The saName and server variables are the same as
# in mcp-eval-rolebinding-guard.
#
# The PipelineRun is named mcp-eval-<pipeline-run-uid>, where
# pipeline-run-uid is the UID of the owner's Konflux PipelineRun, so one
# Konflux run maps to one runner PipelineRun and the name stays within 63
# characters. The server is in the abevalflow/server label.
#
# pipeline-run-uid is asserted by the owner, not verified. A server that
# learned another server's Konflux PipelineRun UID could create
# mcp-eval-<that-uid> first, and the other server's request would then fail
# with "already exists". That is denial of service only, and UIDs are
# unguessable. The abevalflow/server-pipeline-run-uid label and report
# provenance likewise record this owner-asserted value.
#
# Tekton copies PipelineRun labels and annotations onto TaskRuns and their
# pods, which hold the mcp-eval-runner-sa token. Labels could pull those pods
# into another run's NetworkPolicies, and annotations (for example Multus
# networks) could change their networking, so the only labels allowed are
# abevalflow/server=<server> and
# abevalflow/server-pipeline-run-uid=<pipeline-run-uid>, which only help find
# a run's objects, and no annotations are allowed.
#
# The policy sees the PipelineRun after mutating webhooks. Tekton's
# defaulting webhook sets spec.timeouts.pipeline to the cluster default and
# may add an empty metadata (creationTimestamp: null) and status to the
# volumeClaimTemplate; those are allowed. The runner cluster must not run
# other mutating webhooks that add labels or annotations to PipelineRuns at
# create time, or every request is denied. Cluster defaults that add a
# podTemplate (for example Tekton's default pod template) also cause denials.
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: mcp-eval-pipelinerun-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
      - apiGroups: [tekton.dev]
        apiVersions: [v1]
        operations: [CREATE, UPDATE]
        resources: [pipelineruns]
  matchConditions:
    - name: only-server-service-accounts
      expression: request.userInfo.username.startsWith("system:serviceaccount:mcp-eval:")
  variables:
    - name: saName
      expression: request.userInfo.username.replace("system:serviceaccount:mcp-eval:", "")
    - name: server
      expression: >-
        variables.saName.matches("^mcp-eval-.+-sa$")
          ? variables.saName.substring(9, variables.saName.size() - 3) : ""
    # The pipeline-run-uid parameter when it is set exactly once as a string,
    # otherwise "".
    - name: pipelineRunUid
      expression: >-
        has(object.spec.params) &&
          object.spec.params.exists_one(p, p.name == "pipeline-run-uid") &&
          type(object.spec.params.filter(p, p.name == "pipeline-run-uid")[0].value) == string
          ? object.spec.params.filter(p, p.name == "pipeline-run-uid")[0].value : ""
  validations:
    # First, so an UPDATE is reported with this message.
    - expression: request.operation == "CREATE"
      message: "server ServiceAccounts may not update runner PipelineRuns"
    - expression: variables.server != ""
      message: "only ServiceAccounts named mcp-eval-<server>-sa may request MCP evaluations"
    - expression: >-
        has(object.spec.pipelineRef) && has(object.spec.pipelineRef.name) &&
        object.spec.pipelineRef.name == "mcp-eval-runner" &&
        object.spec.pipelineRef.all(k, k == "name") &&
        !has(object.spec.pipelineSpec)
      message: "a runner PipelineRun must reference the mcp-eval-runner Pipeline by name only and must not set pipelineSpec"
    - expression: >-
        has(object.spec.taskRunTemplate) &&
        has(object.spec.taskRunTemplate.serviceAccountName) &&
        object.spec.taskRunTemplate.serviceAccountName == "mcp-eval-runner-sa" &&
        !has(object.spec.taskRunTemplate.podTemplate) &&
        object.spec.taskRunTemplate.all(k, k == "serviceAccountName") &&
        !has(object.spec.taskRunSpecs) &&
        !has(object.spec.status)
      message: "a runner PipelineRun must run as mcp-eval-runner-sa and must not set podTemplate, taskRunSpecs or status"
    # Tekton always sets timeouts.pipeline, so it cannot be forbidden. It is
    # capped, and 0s (no timeout) is rejected. tasks and finally are allowed
    # so a runner timeout still runs the finally cleanup; tasks+finally must
    # not exceed pipeline.
    - expression: >-
        !has(object.spec.timeouts) ||
        (object.spec.timeouts.all(k, k in ["pipeline", "tasks", "finally"]) &&
          (!has(object.spec.timeouts.pipeline) ||
            (duration(object.spec.timeouts.pipeline) > duration("0s") &&
              duration(object.spec.timeouts.pipeline) <= duration("3h"))) &&
          (!has(object.spec.timeouts.tasks) ||
            duration(object.spec.timeouts.tasks) > duration("0s")) &&
          (!has(object.spec.timeouts.finally) ||
            duration(object.spec.timeouts.finally) > duration("0s")) &&
          (!(has(object.spec.timeouts.tasks) && has(object.spec.timeouts.finally) &&
              has(object.spec.timeouts.pipeline)) ||
            (duration(object.spec.timeouts.tasks) + duration(object.spec.timeouts.finally) <=
              duration(object.spec.timeouts.pipeline))))
      message: "a runner PipelineRun may set timeouts pipeline, tasks and finally; each must be >0s, tasks+finally must not exceed pipeline, and pipeline must be at most 3h"
    # Binding a Secret, ConfigMap or existing volume would mount
    # runner-namespace data into runner pods. The claim is exactly what
    # request-mcp-evaluation renders: no data source, selector, storage
    # class, size or access mode of the owner's choosing.
    - expression: >-
        has(object.spec.workspaces) && object.spec.workspaces.size() == 1 &&
        object.spec.workspaces.all(w,
          w.name == "data" &&
          w.all(k, k in ["name", "volumeClaimTemplate"]) &&
          has(w.volumeClaimTemplate) &&
          w.volumeClaimTemplate.all(k, k in ["metadata", "spec", "status"]) &&
          (!has(w.volumeClaimTemplate.metadata) ||
            w.volumeClaimTemplate.metadata.all(k,
              k == "creationTimestamp" && w.volumeClaimTemplate.metadata[k] == null)) &&
          (!has(w.volumeClaimTemplate.status) || w.volumeClaimTemplate.status.size() == 0) &&
          has(w.volumeClaimTemplate.spec) &&
          w.volumeClaimTemplate.spec.all(k, k in ["accessModes", "resources"]) &&
          has(w.volumeClaimTemplate.spec.accessModes) &&
          w.volumeClaimTemplate.spec.accessModes == ["ReadWriteOnce"] &&
          has(w.volumeClaimTemplate.spec.resources) &&
          w.volumeClaimTemplate.spec.resources == {"requests": {"storage": "1Gi"}})
      message: >-
        a runner PipelineRun must bind exactly one workspace, data, to a
        volumeClaimTemplate with only accessModes [ReadWriteOnce] and a 1Gi
        storage request
    - expression: >-
        !has(object.spec.params) ||
        object.spec.params.all(p, p.name in ["component-name", "server-namespace",
          "pipeline-run-uid", "service-name", "service-port", "mcp-path",
          "openapi-url", "openapi-endpoints", "source-artifact", "image-pull-secret",
          "run-behavioral"])
      message: "a runner PipelineRun may only set the allowed parameters"
    # Formats of the owner's values. The runner's tasks put them into object
    # names, URLs and manifests, so they are checked here, not by the request
    # task.
    - expression: >-
        !has(object.spec.params) ||
        object.spec.params.all(p, type(p.value) == string &&
          (!(p.name in ["server-namespace", "service-name"]) ||
            (size(p.value) <= 63 && p.value.matches("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$"))) &&
          (p.name != "image-pull-secret" ||
            (size(p.value) <= 253 && p.value.matches("^[a-z0-9]([-a-z0-9.]*[a-z0-9])?$"))) &&
          (p.name != "service-port" ||
            (p.value.matches("^[0-9]{1,5}$") && int(p.value) >= 1 && int(p.value) <= 65535)) &&
          (p.name != "run-behavioral" || p.value in ["true", "false"]) &&
          (!(p.name in ["mcp-path", "openapi-url", "openapi-endpoints", "source-artifact"]) ||
            p.value.matches("^[ -~]*$")))
      message: >-
        server-namespace and service-name must be lowercase DNS labels,
        image-pull-secret a lowercase DNS subdomain, service-port 1-65535,
        run-behavioral true or false, and mcp-path, openapi-url,
        openapi-endpoints and source-artifact printable ASCII
    - expression: >-
        has(object.spec.params) &&
        object.spec.params.exists_one(p, p.name == "component-name") &&
        object.spec.params.all(p, p.name != "component-name" ||
          (type(p.value) == string && p.value == variables.server))
      message: "component-name must be the server named by your ServiceAccount"
    # A label value and part of the PipelineRun name: mcp-eval-<uid> must fit
    # in 63 characters.
    - expression: >-
        size(variables.pipelineRunUid) <= 54 &&
        variables.pipelineRunUid.matches("^[a-z0-9]([-a-z0-9]*[a-z0-9])?$")
      message: "pipeline-run-uid must be set once, as a lowercase DNS label of at most 54 characters"
    - expression: >-
        has(object.metadata.labels) &&
        "abevalflow/server" in object.metadata.labels &&
        object.metadata.labels["abevalflow/server"] == variables.server
      message: "the abevalflow/server label must be the server named by your ServiceAccount"
    - expression: >-
        has(object.metadata.labels) &&
        "abevalflow/server-pipeline-run-uid" in object.metadata.labels &&
        object.metadata.labels["abevalflow/server-pipeline-run-uid"] == variables.pipelineRunUid
      message: "the abevalflow/server-pipeline-run-uid label must be the pipeline-run-uid parameter"
    # With the two checks above: exactly those two labels.
    - expression: >-
        has(object.metadata.labels) && object.metadata.labels.size() == 2 &&
        (!has(object.metadata.annotations) || object.metadata.annotations.size() == 0) &&
        !has(object.metadata.ownerReferences) &&
        !has(object.metadata.finalizers) &&
        !has(object.metadata.generateName)
      message: >-
        a runner PipelineRun may only have the abevalflow/server and
        abevalflow/server-pipeline-run-uid labels, and no annotations,
        ownerReferences, finalizers or generateName
    - expression: object.metadata.name == "mcp-eval-" + variables.pipelineRunUid
      message: "the PipelineRun name must be mcp-eval-<pipeline-run-uid>"
    # Anything else in spec (for example managedBy) is not allowed.
    - expression: >-
        object.spec.all(k, k in ["pipelineRef", "params", "workspaces",
          "taskRunTemplate", "timeouts"])
      message: "a runner PipelineRun may only set pipelineRef, params, workspaces, taskRunTemplate and timeouts"
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: mcp-eval-pipelinerun-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  policyName: mcp-eval-pipelinerun-guard
  validationActions: [Deny]
  matchResources:
    namespaceSelector:
      matchLabels:
        kubernetes.io/metadata.name: mcp-eval-runner
```

##### ConfigMap write guard

```yaml
# Admission policy for ConfigMap writes by mcp-eval-runner-sa.
#
# Server namespaces are created per run, so the runner's server-namespace
# ClusterRole (runner-namespace.yaml) is bound cluster-wide, and RBAC cannot
# limit ConfigMap create by name. This policy narrows the runner's ConfigMap
# writes: in the mcp-eval-runner namespace it may create, update and delete
# any ConfigMap (the facts ConfigMaps, created with generateName, and
# per-run cleanup); in any other
# namespace only ConfigMap mcp-eval-results in an mcp-eval-* namespace
# (collect-mcp-eval-results). request.name is used, so it also covers DELETE, and a
# create with generateName (empty name) is denied outside the runner
# namespace.
#
# Read access cannot be narrowed by admission: the runner can still read
# pods, Deployments, StatefulSets and events, and get the named Secret, in
# every namespace. Binding the server-namespace ClusterRole with
# a RoleBinding in each server namespace instead of cluster-wide is the
# follow-up.
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: mcp-eval-runner-write-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
      - apiGroups: [""]
        apiVersions: [v1]
        operations: [CREATE, UPDATE, DELETE]
        resources: [configmaps]
  matchConditions:
    - name: only-runner-service-account
      expression: request.userInfo.username == "system:serviceaccount:mcp-eval-runner:mcp-eval-runner-sa"
  validations:
    - expression: >-
        request.namespace == "mcp-eval-runner" ||
        (request.namespace.startsWith("mcp-eval-") &&
          request.name == "mcp-eval-results")
      message: >-
        mcp-eval-runner-sa may write ConfigMaps only in mcp-eval-runner, or
        ConfigMap mcp-eval-results in an mcp-eval-* namespace
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: mcp-eval-runner-write-guard
  labels:
    app.kubernetes.io/name: mcp-eval
spec:
  policyName: mcp-eval-runner-write-guard
  validationActions: [Deny]
```

This creates:

| Resource | Purpose |
|---|---|
| Namespace `mcp-eval-runner` | Holds the runner Pipeline, its runs and the shared Secrets |
| ServiceAccount `mcp-eval-runner-sa` | Runs the runner's TaskRuns |
| Role and RoleBinding `mcp-eval-runner` | `mcp-eval-runner-sa` in the runner namespace: evaluator Jobs and their logs, per-run NetworkPolicies, the facts ConfigMaps, cleanup by the `abevalflow/run` label, and listing TaskRuns. It has no access to Secrets |
| ClusterRole and ClusterRoleBinding `mcp-eval-runner-run-access` | `mcp-eval-runner-sa` in server namespaces: read namespaces, pods, Deployments, StatefulSets and events, create `mcp-eval-results`. It never deletes anything |
| Role and RoleBinding `mcp-eval-runner-secret-read` | Created by `create-namespace` in each server namespace: lets `mcp-eval-runner-sa` `get` the Secret named by the owner's `image-pull-secret` param there and nowhere else |
| Role and RoleBinding `mcp-eval-runner-requester` | Group `system:serviceaccounts:mcp-eval`: `create` and `get` on PipelineRuns, `get` on TaskRuns and `pods/log` in the runner namespace. No `list`, no Secrets, no pod objects |
| ResourceQuota `mcp-eval-runner` | Caps PipelineRuns (20) and pods (60) in the runner namespace |
| NetworkPolicy `mcp-eval-runner-eval-default-deny` | Denies all ingress and egress of evaluator pods (`abevalflow/runner-eval=true`) unless a policy allows it |
| NetworkPolicies `mcp-eval-runner-llm-egress` and `mcp-eval-runner-compass-egress` | Egress of pods labeled `abevalflow/llm-access` and `abevalflow/compass-access` to the maintainers' LLM and Compass endpoints. Static: every run uses the same endpoints |
| ValidatingAdmissionPolicy `mcp-eval-pipelinerun-guard` | Limits the PipelineRuns server ServiceAccounts may create; see below |
| ValidatingAdmissionPolicy `mcp-eval-runner-write-guard` | Allows `mcp-eval-runner-sa` to write ConfigMaps only in `mcp-eval-runner`, or ConfigMap `mcp-eval-results` in `mcp-eval-*` namespaces |
| Pipeline `mcp-eval-runner` | The evaluation itself |

Tune the quota numbers to the cluster. The quota is shared by all servers: a
server that starts many runs can use it up and delay the others.

**Never label `mcp-eval-runner` with `abevalflow/server` or
`abevalflow/type`.** The namespace and RoleBinding guards let a server
ServiceAccount delete or bind roles only in `mcp-eval-*` namespaces labeled
with its own server, and the network policies treat `abevalflow/type=mcp-eval`
namespaces as server namespaces. Without those labels, owners cannot touch the
runner namespace.

#### What the PipelineRun guard allows

`mcp-eval-pipelinerun-guard` applies to PipelineRuns that server
ServiceAccounts create in `mcp-eval-runner`. It is the security boundary of
the runner. A PipelineRun must:

- reference the `mcp-eval-runner` Pipeline by name, with no `pipelineSpec`
- run as `mcp-eval-runner-sa`, with no `podTemplate`, `taskRunSpecs` or
  other overrides
- set only the parameters `component-name`, `server-namespace`,
  `pipeline-run-uid`, `service-name`, `service-port`, `mcp-path`,
  `openapi-url`, `openapi-endpoints`, `source-artifact`, `image-pull-secret`
  and `run-behavioral`, with values of the expected format: DNS labels for
  `server-namespace` and `service-name`, a DNS subdomain for
  `image-pull-secret`, a port for `service-port`, `true` or `false` for
  `run-behavioral`, and printable ASCII for the free-text values
- bind exactly one workspace, `data`, to a 1Gi `ReadWriteOnce`
  `volumeClaimTemplate`
- set `component-name` and the label `abevalflow/server` to the server named
  by the caller's ServiceAccount
- set `pipeline-run-uid` once, as a lowercase DNS label of at most 54
  characters, and the label `abevalflow/server-pipeline-run-uid` to the same
  value; carry no other labels and no annotations
- be named `mcp-eval-<pipeline-run-uid>`
- set `timeouts.pipeline`, `timeouts.tasks` and `timeouts.finally` (each
  greater than 0s, tasks+finally at most pipeline, pipeline at most 3h)

It denies every UPDATE by a server ServiceAccount. Owners pass the UID of
their Konflux PipelineRun as `pipeline-run-uid`, so one Konflux run maps to
one runner PipelineRun.

#### Runner access and limitations

- **Read access in server namespaces is cluster-wide.** Server namespaces are
  created per run and RBAC cannot match a name prefix, so
  `mcp-eval-runner-run-access` is bound cluster-wide: `mcp-eval-runner-sa`
  can read pods, Deployments, StatefulSets and events, and get the named
  ConfigMaps, in every namespace. `mcp-eval-runner-write-guard`
  limits its ConfigMap writes; read access cannot be narrowed by admission.
  The pull Secret is the exception: `create-namespace` binds
  `mcp-eval-runner-secret-read` in each server namespace, so the runner can
  read `image-pull-secret` only there.
- **A server can block another server's run.** `pipeline-run-uid` is
  asserted by the owner. A server that knows another server's Konflux
  PipelineRun UID could create `mcp-eval-<that-uid>` first, and the other
  server's request then fails with `already exists`. This is denial of
  service only, and UIDs are unguessable.
- **OpenShift Pipelines creates a `pipeline` ServiceAccount** with edit
  rights in `mcp-eval-runner`. The guard pins `mcp-eval-runner-sa`, so
  owners cannot use it. Maintainers should not run other workloads in the
  namespace.
- **Static evaluation extracts owner source in a privileged pod.** The
  `mcp-static-eval-oci-ta` task extracts the owner's trusted artifact in a
  pod that holds the runner SA token, which can read the owner's pull Secret.
  The credentials go to an in-memory volume that only the pull step mounts,
  and that step deletes them when it ends. After extraction, the task deletes
  symlinks from the extracted source to prevent path traversal during the
  scan. Running the scan as a Job under the `default` ServiceAccount is a
  follow-up.
- **Owners still choose what is evaluated.** They deploy their own server and
  supply the source artifact. The runner generates every fact itself, but
  the facts describe what the owner deployed.

### 5. Secrets

Create them in `mcp-eval-runner`. Only the runner uses them: the runner's
the evaluator Jobs that need a Secret mount it. The runner ServiceAccount
cannot read them. The tasks do not check
that the Secrets exist before they run, so verify them once after setup
(leave out `mcp-eval-ca` if you did not create it):

```bash
oc get secrets -n mcp-eval-runner \
  mcp-eval-llm-agent mcp-eval-llm-judge mcp-eval-compass mcp-eval-ca
```

| Secret | Keys | Required | Used by |
|--------|------|----------|---------|
| `mcp-eval-llm-agent` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name` | For behavioral eval | LLM that runs the evaluation scenarios (fill only the active provider) |
| `mcp-eval-llm-judge` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name` | For behavioral eval | LLM that judges the scenario results. Currently only `model-name` is used; the API keys and base URLs are inherited from the agent Secret |
| `mcp-eval-compass` | `api-key`, `compass-url` | For Compass publishing | Compass access for publishing results |
| `mcp-eval-ca` | `ca.crt` | Optional | Private CA for internal endpoints; otherwise system CAs are used |

The addresses the evaluator Jobs may reach for these services are not in the
Secrets; they are in the static NetworkPolicies `mcp-eval-runner-llm-egress`
and `mcp-eval-runner-compass-egress`. See
[Network isolation](#6-network-isolation).

#### Example: create the Secrets

```bash
oc create secret generic mcp-eval-llm-agent --namespace=mcp-eval-runner \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<model>'

oc create secret generic mcp-eval-llm-judge --namespace=mcp-eval-runner \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<judge-model>'

oc create secret generic mcp-eval-compass --namespace=mcp-eval-runner \
  --from-literal=api-key='<compass-api-key>' \
  --from-literal=compass-url='<compass-soundcheck-url>'

oc create secret generic mcp-eval-ca --namespace=mcp-eval-runner \
  --from-file=ca.crt=<path-to-ca-certificate>
```

#### Remove the old Secrets namespace

Earlier setups kept these Secrets in `mcp-eval-secrets`, readable by every
server ServiceAccount through the RoleBinding `mcp-eval-secret-rb`. After
creating the Secrets in `mcp-eval-runner`, delete both:

```bash
oc delete rolebinding mcp-eval-secret-rb -n mcp-eval-secrets
oc delete namespace mcp-eval-secrets
```

Leftover server namespaces from earlier runs may still hold copies of the
Secrets; delete them (see
[Find or remove leftover namespaces](#find-or-remove-leftover-namespaces)).
Every server could read the old Secrets, so consider rotating the
credentials.

### 6. Network isolation

Server namespaces and evaluator pods are isolated by three kinds of policy:

- **AdminNetworkPolicy (ANP), cluster-wide:** blocks egress from server namespaces,
  and from evaluator pods in `mcp-eval-runner`, into the rest of the cluster.
  NetworkPolicies cannot override it.
- **BaselineAdminNetworkPolicy (BANP), cluster-wide:** denies all ingress and
  egress of server namespaces by default.
- **NetworkPolicies:**
  - In each server namespace, `create-namespace` installs a default-deny policy,
    then opens DNS, traffic between the chart pods, the chart pods' egress to
    the `backend-endpoints` key of the owner's `mcp-endpoints` Secret, and
    ingress to the chart pods on `service-port` from `abevalflow/mcp-client`
    pods in `mcp-eval-runner` (`mcp-eval-runner-ingress`). It ignores the `openapi-endpoints` key of the
    owner's Secret: `request-mcp-evaluation` reads that key and passes it to the
    runner Pipeline.
  - In `mcp-eval-runner`, `mcp-eval-runner-eval-default-deny` denies all
    traffic of evaluator pods. Two static policies, set up once by the
    maintainers, allow the LLM pods (`abevalflow/llm-access`) and the Compass
    pods (`abevalflow/compass-access`) to reach their endpoints. For each run,
    `prepare-mcp-eval-run` adds egress policies that select the run's pods by
    `abevalflow/run=<runner PipelineRun UID>`: DNS and the run's own MCP
    server for all of them, and, if the request carries `openapi-endpoints`,
    those for the OpenAPI pod. `collect-mcp-eval-results` deletes
    them.

The BANP and the default-deny NetworkPolicy are two layers of the same
default; only the NetworkPolicy also blocks ingress from outside the cluster.
Server ServiceAccounts cannot change the ANP or BANP, can create but not
change or delete NetworkPolicies in their server namespaces, and cannot touch
NetworkPolicies in `mcp-eval-runner`. A kubeconfig holder can still add
NetworkPolicies that open external egress from their own server namespace. That
is acceptable, because owners choose their own backends; the ANP keeps the
cluster itself out of reach.

`openapi-endpoints` is an owner-supplied parameter, so it is not trusted:
`prepare-mcp-eval-run` validates every entry, and it only opens egress for the
run's own OpenAPI pod.

The NetworkPolicies grant access by pod label, each with the value `"true"`.
A task's Job template sets the labels for what it needs, so a new MCP evaluator
needs no change to `create-namespace` or `prepare-mcp-eval-run`:

| Label | Where | Grants | Set by |
|---|---|---|---|
| `abevalflow/mcp-server` | Server namespace | Ingress from the run's evaluator pods on `service-port`, traffic between chart pods, egress to `backend-endpoints` | `deploy-mcp`, on chart pods |
| `abevalflow/runner-eval` | `mcp-eval-runner` | Nothing by itself: selects the pod for the default-deny NetworkPolicy, the ANP and `mcp-eval-deny-host-access` | Every evaluator Job |
| `abevalflow/mcp-client` | `mcp-eval-runner` | Nothing by itself: server namespaces allow ingress from MCP client pods in `mcp-eval-runner` on `service-port`, and the runner-side per-run egress policy limits each pod to its own run's MCP server | `mcp-conformance-eval`, `mcp-behavioral-eval` |
| `abevalflow/openapi-access` | `mcp-eval-runner` | Egress to `openapi-endpoints` | `mcp-conformance-eval` |
| `abevalflow/llm-access` | `mcp-eval-runner` | Egress to the LLM endpoints (`mcp-eval-runner-llm-egress`) | `mcp-behavioral-eval` |
| `abevalflow/compass-access` | `mcp-eval-runner` | Egress to the Compass endpoints (`mcp-eval-runner-compass-egress`) | `publish-to-compass` |

Evaluator pods also carry `abevalflow/run=<runner PipelineRun UID>`, which
the per-run policies select on. The `abevalflow/server` and
`abevalflow/server-pipeline-run-uid` labels only help find a run's objects
(see [Find a run on the runner](#find-a-run-on-the-runner)); nothing selects
on them.

The access labels matter only in `mcp-eval-runner`, where owners cannot
create pods, so there they are a security boundary. In a server namespace,
`abevalflow/mcp-server` only routes traffic: the kubeconfig holder can label
their own pods, but that affects only their own server.

Requirements:

- OpenShift 4.17 or later with OVN-Kubernetes.
- Only cluster-admins and server ServiceAccounts may set the `abevalflow/type`
  namespace label, which both cluster policies select on. The namespace guard
  enforces this for server ServiceAccounts.
- MCP backends must run outside the cluster, or in the server namespace itself.
- LLM, Compass and OpenAPI endpoints must run outside the cluster.

Install these once:

1. **ANP.** The first rule passes DNS on to the NetworkPolicies. The others
   deny egress to every non-server namespace, to all nodes (API server, kubelets,
   routers) and to the cloud metadata address. An ANP cannot select "the same
   namespace", so traffic between server namespaces is blocked by the BANP and
   the receiving namespace's NetworkPolicies instead.

   ```yaml
   apiVersion: policy.networking.k8s.io/v1alpha1
   kind: AdminNetworkPolicy
   metadata:
     name: mcp-eval-cluster-isolation
     labels:
       app.kubernetes.io/name: mcp-eval
   spec:
     # Lower numbers take precedence. Pick a priority no other ANP uses, and
     # check that no ANP with a lower number allows or passes egress from run
     # namespaces.
     priority: 50
     subject:
       namespaces:
         matchLabels:
           abevalflow/type: mcp-eval
     egress:
     # Must match the dns-namespace and dns-port parameters of create-namespace
     - name: pass-dns
       action: Pass
       to:
       - namespaces:
           matchLabels:
             kubernetes.io/metadata.name: openshift-dns
       ports:
       - portNumber:
           protocol: UDP
           port: 5353
       - portNumber:
           protocol: TCP
           port: 5353
     - name: deny-other-namespaces
       action: Deny
       to:
       - namespaces:
           matchExpressions:
           - key: abevalflow/type
             operator: NotIn
             values: [mcp-eval]
     - name: deny-nodes
       action: Deny
       to:
       - nodes: {}
     - name: deny-cloud-metadata
       action: Deny
       to:
       - networks:
         - 169.254.169.254/32
   ```

   A second ANP applies the same blocking to the evaluator pods in
   `mcp-eval-runner` (an ANP has a single subject). It passes DNS and egress
   to MCP server pods (`abevalflow/mcp-server`) in server namespaces on to the
   NetworkPolicies, which allow only the run's own MCP server, and denies
   every other namespace, the nodes and the cloud metadata address. The
   runner's own TaskRun pods are not selected, because they need the
   Kubernetes API. The matching ingress at server namespaces needs no ANP rule:
   the ANP above has no ingress rules, and `mcp-eval-runner-ingress`
   overrides the BANP's default deny.

   ```yaml
   apiVersion: policy.networking.k8s.io/v1alpha1
   kind: AdminNetworkPolicy
   metadata:
     name: mcp-eval-runner-eval-isolation
     labels:
       app.kubernetes.io/name: mcp-eval
   spec:
     # Pick a priority no other ANP uses, and check that no ANP with a lower
     # number allows or passes egress from evaluator pods.
     priority: 51
     subject:
       pods:
         namespaceSelector:
           matchLabels:
             kubernetes.io/metadata.name: mcp-eval-runner
         podSelector:
           matchLabels:
             abevalflow/runner-eval: "true"
     egress:
     # Must match the dns-namespace and dns-port parameters of prepare-mcp-eval-run
     - name: pass-dns
       action: Pass
       to:
       - namespaces:
           matchLabels:
             kubernetes.io/metadata.name: openshift-dns
       ports:
       - portNumber:
           protocol: UDP
           port: 5353
       - portNumber:
           protocol: TCP
           port: 5353
     - name: pass-mcp-servers
       action: Pass
       to:
       - pods:
           namespaceSelector:
             matchLabels:
               abevalflow/type: mcp-eval
           podSelector:
             matchLabels:
               abevalflow/mcp-server: "true"
     - name: deny-cluster-namespaces
       action: Deny
       to:
       - namespaces: {}
     - name: deny-nodes
       action: Deny
       to:
       - nodes: {}
     - name: deny-cloud-metadata
       action: Deny
       to:
       - networks:
         - 169.254.169.254/32
   ```

2. **BANP.** It also covers server namespaces before their NetworkPolicies exist,
   and namespaces created without any. A cluster has at most one BANP, named
   `default`. If yours already exists, add these rules only if its subject
   selects just server namespaces, and place them before any Allow rule that
   matches the same traffic. Otherwise, server namespaces created without
   NetworkPolicies are not denied by default (the ANP still blocks the
   cluster).

   ```yaml
   apiVersion: policy.networking.k8s.io/v1alpha1
   kind: BaselineAdminNetworkPolicy
   metadata:
     name: default
     labels:
       app.kubernetes.io/name: mcp-eval
   spec:
     subject:
       namespaces:
         matchLabels:
           abevalflow/type: mcp-eval
     ingress:
     - name: mcp-eval-default-deny-ingress
       action: Deny
       from:
       - namespaces: {}
     egress:
     - name: mcp-eval-default-deny-egress
       action: Deny
       to:
       - namespaces: {}
       - nodes: {}
       - networks:
         - 0.0.0.0/0
         - ::/0
   ```

3. **Admission policy: no host access.** None of the policies above apply
   to host-network pods, so this rejects them in server namespaces and
   evaluator pods in `mcp-eval-runner` (the second binding). It also
   rejects the other ways a pod can reach the node: `hostPath` volumes,
   privileged containers, and the host PID and IPC namespaces. OpenShift's
   default `restricted-v2` SCC already rejects these; the policy keeps them
   blocked even if a run pod is admitted under a more permissive SCC.

   ```yaml
   apiVersion: admissionregistration.k8s.io/v1
   kind: ValidatingAdmissionPolicy
   metadata:
     name: mcp-eval-deny-host-access
   spec:
     failurePolicy: Fail
     matchConstraints:
       resourceRules:
         - apiGroups: [""]
           apiVersions: ["v1"]
           operations: ["CREATE", "UPDATE"]
           resources: ["pods"]
           scope: Namespaced
     variables:
       - name: containers
         expression: >-
           object.spec.containers +
           (has(object.spec.initContainers) ? object.spec.initContainers : []) +
           (has(object.spec.ephemeralContainers) ? object.spec.ephemeralContainers : [])
     validations:
       - expression: "!has(object.spec.hostNetwork) || !object.spec.hostNetwork"
         message: Host networking is forbidden in MCP evaluation namespaces.
       - expression: "!has(object.spec.hostPID) || !object.spec.hostPID"
         message: The host PID namespace is forbidden in MCP evaluation namespaces.
       - expression: "!has(object.spec.hostIPC) || !object.spec.hostIPC"
         message: The host IPC namespace is forbidden in MCP evaluation namespaces.
       - expression: "!has(object.spec.volumes) || object.spec.volumes.all(v, !has(v.hostPath))"
         message: hostPath volumes are forbidden in MCP evaluation namespaces.
       - expression: >-
           variables.containers.all(c, !has(c.securityContext) ||
           !has(c.securityContext.privileged) || !c.securityContext.privileged)
         message: Privileged containers are forbidden in MCP evaluation namespaces.
   ---
   apiVersion: admissionregistration.k8s.io/v1
   kind: ValidatingAdmissionPolicyBinding
   metadata:
     name: mcp-eval-deny-host-access
   spec:
     policyName: mcp-eval-deny-host-access
     validationActions: [Deny]
     matchResources:
       namespaceSelector:
         matchLabels:
           abevalflow/type: mcp-eval
   ---
   apiVersion: admissionregistration.k8s.io/v1
   kind: ValidatingAdmissionPolicyBinding
   metadata:
     name: mcp-eval-deny-host-access-runner
   spec:
     policyName: mcp-eval-deny-host-access
     validationActions: [Deny]
     matchResources:
       namespaceSelector:
         matchLabels:
           kubernetes.io/metadata.name: mcp-eval-runner
       objectSelector:
         matchLabels:
           abevalflow/runner-eval: "true"
   ```

## Onboarding an MCP server

For each MCP server:

1. **Create the server's ServiceAccount and a kubeconfig for it.** No RBAC is
   needed; the ServiceAccount gets its permissions from the
   [setup](#target-cluster-setup).

   Use a long-lived ServiceAccount token Secret. A token from `oc create token`
   expires and would break the MCP server's pipelines.

   Log in to the target cluster as cluster-admin and set the variables at the
   top of the snippet:
   - `SERVER`: the MCP server's name, which is its repository name
     (`{{repo_name}}` in the Konflux build pipeline). The evaluation tasks call it
     `component-name`.
   - `ORG`: the organization that owns the MCP server's repository. It is
     recorded on the ServiceAccount.

   Server names must be unique on the cluster. If the name is taken, the
   snippet stops without creating anything; onboard the server under another
   name and have its owners pass that name as `component-name`.
   - `API_URL`: the target cluster API URL (`oc whoami --show-server`).

   ```bash
   SERVER=<mcp-server-name>
   ORG=<github-org>
   API_URL=<target-api-url>
   CLUSTER_NAME=mcp-eval-target
   SA=mcp-eval-${SERVER}-sa
   KC=mcp-eval-${SERVER}.kubeconfig

   # Stop if the name is taken, so the kubeconfig never uses another server's identity
   if oc get sa ${SA} -n mcp-eval >/dev/null 2>&1; then
     OWNER=$(oc get sa ${SA} -n mcp-eval -o jsonpath='{.metadata.annotations.abevalflow/org}')
     echo "ERROR: MCP server '${SERVER}' is already onboarded for organization '${OWNER}'." >&2
   elif oc create -f - <<EOF
   apiVersion: v1
   kind: ServiceAccount
   metadata:
     name: ${SA}
     namespace: mcp-eval
     labels:
       app.kubernetes.io/name: mcp-eval
       abevalflow/server: ${SERVER}
     annotations:
       abevalflow/org: ${ORG}
   ---
   apiVersion: v1
   kind: Secret
   metadata:
     name: ${SA}-token
     namespace: mcp-eval
     labels:
       app.kubernetes.io/name: mcp-eval
       abevalflow/server: ${SERVER}
     annotations:
       kubernetes.io/service-account.name: ${SA}
   type: kubernetes.io/service-account-token
   EOF
   then
     # Wait up to 60 seconds for the token to be filled in
     for _ in $(seq 60); do
       TOKEN=$(oc get secret ${SA}-token -n mcp-eval \
         -o jsonpath='{.data.token}' | base64 -d)
       [ -n "$TOKEN" ] && break
       sleep 1
     done
     if [ -n "$TOKEN" ]; then
       # Save the cluster CA certificate
       oc get secret ${SA}-token -n mcp-eval \
         -o jsonpath='{.data.ca\.crt}' | base64 -d > ca.crt

       oc config --kubeconfig="$KC" set-cluster "$CLUSTER_NAME" --server="$API_URL" \
         --certificate-authority=ca.crt --embed-certs=true
       oc config --kubeconfig="$KC" set-credentials "$SA" --token="$TOKEN"
       oc config --kubeconfig="$KC" set-context "$CLUSTER_NAME" --cluster="$CLUSTER_NAME" \
         --user="$SA" --namespace=default
       oc config --kubeconfig="$KC" use-context "$CLUSTER_NAME"
     else
       echo "ERROR: token not generated for ${SA}" >&2
     fi
   fi
   ```

   The snippet creates two files in your current directory: `ca.crt` and
   `mcp-eval-<mcp-server-name>.kubeconfig`. The CA is embedded in the
   kubeconfig, so you can delete `ca.crt`.

   Optionally, check that the kubeconfig works:

   ```bash
   oc --kubeconfig="$KC" auth can-i create namespaces   # must print "yes"
   oc --kubeconfig="$KC" auth can-i create pipelineruns -n mcp-eval-runner   # must print "yes"
   oc --kubeconfig="$KC" auth can-i get secrets -n mcp-eval-runner   # must print "no"
   ```

2. **Hand the kubeconfig to the MCP server owners.** They store it as the Secret
   `mcp-eval-<mcp-server-name>-kubeconfig` in their Konflux tenant namespace, as
   described in the user guide.
3. **Point the owners to the
   [user guide prerequisites](mcp-evaluation-usage.md#prerequisites)** for
   everything else they must set up.

## Operations

### Find or remove leftover namespaces

`teardown-namespace` runs in the `finally` block, but a cancelled or crashed
PipelineRun can leave a namespace behind. Server namespaces are labeled:

```bash
oc get namespaces -l abevalflow/type=mcp-eval                # all servers
oc get namespaces -l abevalflow/server=<mcp-server-name>   # one server only
oc delete namespace <mcp-eval-...>                         # remove one
```

### Find a run on the runner

Every object of an evaluation in `mcp-eval-runner` (the PipelineRun, its
TaskRuns and pods, the evaluator Jobs and pods, the facts ConfigMap and the
per-run NetworkPolicies) and the `mcp-eval-results` ConfigMap in the run
namespace carry two labels: `abevalflow/server=<mcp-server-name>` and
`abevalflow/server-pipeline-run-uid=<uid>`, where `<uid>` is the UID of the
owner's Konflux PipelineRun. The runner PipelineRun is named
`mcp-eval-<uid>`.

```bash
# One Konflux run
oc get pipelineruns,taskruns,jobs,pods,configmaps,networkpolicies \
  -n mcp-eval-runner -l abevalflow/server-pipeline-run-uid=<uid>

# All runs of one server
oc get pipelineruns -n mcp-eval-runner -l abevalflow/server=<mcp-server-name>
```

These labels are only for finding objects. The per-run NetworkPolicies and
the cleanup in `collect-mcp-eval-results` select on `abevalflow/run`, the runner
PipelineRun's own UID. When a run fails, `request-mcp-evaluation` prints the
log tail of each failed task in the owner's PipelineRun.

`collect-mcp-eval-results` deletes the run's Jobs, ConfigMaps and NetworkPolicies.
If it could not run, delete them by the runner PipelineRun's UID:

```bash
RUNNER_PIPELINE_RUN_UID=$(oc get pipelinerun mcp-eval-<uid> -n mcp-eval-runner -o jsonpath='{.metadata.uid}')
oc delete jobs,configmaps,networkpolicies -n mcp-eval-runner -l abevalflow/run=${RUNNER_PIPELINE_RUN_UID}
```

If the pruner already removed the runner PipelineRun, delete them by the
owner's PipelineRun UID instead:

```bash
oc delete jobs,configmaps,networkpolicies -n mcp-eval-runner -l abevalflow/server-pipeline-run-uid=<uid>
```

### Rotate a credential

Replace the Secret in `mcp-eval-runner` (`oc create secret ... --dry-run=client -o yaml | oc apply -f -`).
The runner reads the Secrets at run time, so the next run picks up the new
value; no pipeline change is needed.

To rotate an MCP server kubeconfig, first let in-flight runs finish. A run that
calls the cluster after its token is revoked fails and can leave its namespace
behind.

1. Ask the owners to pause new evaluation runs and confirm that none are still
   running or queued in their tenant. A queued run has not created its
   namespace yet, so the check below cannot see it. Then wait until the server
   has no namespaces left apart from known leftovers (see
   [above](#find-or-remove-leftover-namespaces)):

   ```bash
   oc get namespaces -l abevalflow/server=<mcp-server-name>
   ```

2. Delete the server's ServiceAccount and token Secret. Deleting the token
   revokes it, and deleting the ServiceAccount lets you reuse the generation
   script:

   ```bash
   oc delete serviceaccount,secret -n mcp-eval -l abevalflow/server=<mcp-server-name>
   ```

3. Repeat [onboarding](#onboarding-an-mcp-server) step 1 with the same `ORG`.
4. Have the owners update `mcp-eval-<mcp-server-name>-kubeconfig`, then resume
   runs.

### Offboard an MCP server

Delete the server's ServiceAccount and token Secret, then any namespaces it left
behind:

```bash
oc delete serviceaccount,secret -n mcp-eval -l abevalflow/server=<mcp-server-name>
oc delete namespace -l abevalflow/server=<mcp-server-name>
oc delete pipelineruns -n mcp-eval-runner -l abevalflow/server=<mcp-server-name>
```

### Publish a new task version

Each task is published as a versioned bundle at
`quay.io/ecosystem-appeng/konflux-skill-evaluation/<task>:<version>`, which is
what MCP server pipelines reference in their `.tekton/*.yaml` files. After
publishing a new version, MCP server owners update the tag there. Existing pipelines keep using the version
they reference.

The runner Pipeline references its tasks (`prepare-mcp-eval-run`,
`wait-ready`, the MCP evaluators, `generate-compass-facts`,
`publish-to-compass` and `collect-mcp-eval-results`) by bundle tag in
the [Runner Pipeline](#runner-pipeline) section of this guide. Owners do not
reference them. To roll out a new version of one of them, publish it, update
the tag in the Pipeline manifest and re-apply it
([Apply the manifests](#apply-the-manifests)). Running PipelineRuns keep
the Pipeline they started with.

If a new version changes the target cluster resources the tasks rely on (for
example a renamed ClusterRole or ServiceAccount), create the new resources on
the target cluster **before** announcing the version, and keep the old ones
until no pipeline uses the previous version.
