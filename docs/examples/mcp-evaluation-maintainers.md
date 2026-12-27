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
    kc[/"Secret<br/>mcp-eval-#lt;mcp-server-name#gt;-kubeconfig"/]
    ips[/"Secret<br/>image-pull-secret"/]
    git[/"Secret<br/>git-secret"/]
  end

  subgraph target["Target test cluster (shared)"]
    subgraph ids["namespace: mcp-eval"]
      sa["ServiceAccount per server<br/>mcp-eval-#lt;server#gt;-sa"]
    end
    subgraph def["namespace: mcp-eval-secrets"]
      creds[/"Secrets<br/>mcp-eval-llm-agent<br/>mcp-eval-llm-judge<br/>mcp-eval-compass<br/>mcp-eval-ca"/]
    end
    subgraph run["namespace: mcp-eval-#lt;run#gt; (per run)"]
      mcp["Deployed MCP server"]
      jobs["Evaluation Jobs"]
    end
  end

  kc -.-> pr
  ips -.-> pr
  git -.-> pr
  pr -- "authenticates as<br/>its own ServiceAccount" --> sa
  sa -- "creates, deploys into,<br/>tears down its own runs" --> run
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
  style ids fill:#0d1f33,stroke:#42a5f5,color:#90caf9
  style def fill:#0d1f33,stroke:#42a5f5,color:#90caf9
  style run fill:#2b1a0a,stroke:#ffa726,color:#ffcc80
  linkStyle default stroke:#90a4ae,color:#cfd8dc
```

- Pipeline tasks run in the MCP server's Konflux tenant namespace and reach the target
  cluster with the kubeconfig Secret.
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
- Run namespaces cannot reach the rest of the cluster, and all traffic is
  denied by default; `create-namespace` opens only what the run needs. See
  [Network isolation](#6-network-isolation).
- LLM and Compass credentials are stored only on the target cluster. The
  tasks copy them from `mcp-eval-secrets` into the per-run namespace at run time. All
  servers can read the shared Secrets; the copies in a run namespace are
  readable only by the server that owns it.

## Target cluster setup

Perform this setup once, as a cluster-admin on the target cluster. The shared
Secrets, their Role and RoleBinding are created in the dedicated
`mcp-eval-secrets` namespace; the per-server ServiceAccounts live in `mcp-eval`; ClusterRoles, ClusterRoleBindings
and admission policies are cluster-wide. Nothing here changes when you onboard
a server.

> Keep the resource names as written below. The `create-namespace` task refers
> to the ClusterRole `mcp-eval-ephemeral-access-cr` by name and binds it to the
> server's ServiceAccount in `mcp-eval`.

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
two kinds: `create-namespace` binding `mcp-eval-ephemeral-access-cr` to the
server's own ServiceAccount, and charts binding their own Role to
ServiceAccounts in the same namespace. Without it a ServiceAccount could grant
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
    message: "a server ServiceAccount may only create RoleBindings in run namespaces it owns"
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
          (!has(s.namespace) || s.namespace == request.namespace)))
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

### 3. RBAC: access inside each per-run namespace

`create-namespace` binds this ClusterRole to the server's own ServiceAccount, with
a RoleBinding, in every per-run namespace. No other server's ServiceAccount is
bound there, so a run namespace is reachable only by its owner.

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
- apiGroups: [""]
  resources: [pods/exec]
  verbs: [create]
```

### 4. RBAC: read the evaluation Secrets

Every server ServiceAccount (the group `system:serviceaccounts:mcp-eval`) can read
the shared Secrets in `mcp-eval-secrets`, so tasks can copy them into the run namespace.
Keep this namespace dedicated to these Secrets: do not run workloads in it or
grant other users access to it.

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: mcp-eval-secrets
  labels:
    app.kubernetes.io/name: mcp-eval
---
apiVersion: rbac.authorization.k8s.io/v1
kind: Role
metadata:
  name: mcp-eval-secret-r
  namespace: mcp-eval-secrets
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
  namespace: mcp-eval-secrets
  labels:
    app.kubernetes.io/name: mcp-eval
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: Role
  name: mcp-eval-secret-r
subjects:
- kind: Group
  apiGroup: rbac.authorization.k8s.io
  name: system:serviceaccounts:mcp-eval
```

### 5. Secrets

| Secret | Keys | Required | Used by |
|--------|------|----------|---------|
| `mcp-eval-llm-agent` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name`, `egress-endpoints` | For behavioral eval | LLM that runs the evaluation scenarios (fill only the active provider) |
| `mcp-eval-llm-judge` | `openai-api-key`, `openai-base-url`, `anthropic-api-key`, `anthropic-base-url`, `model-name`, `egress-endpoints` | For behavioral eval | LLM that judges the scenario results. Currently only `model-name` is used; the API keys and base URLs are inherited from the agent Secret |
| `mcp-eval-compass` | `api-key`, `compass-url`, `egress-endpoints` | For Compass publishing | Compass access for publishing results |
| `mcp-eval-ca` | `ca.crt` | Optional | Private CA for internal endpoints; otherwise system CAs are used |

The `egress-endpoints` key lists the addresses the evaluation Jobs may reach
for that Secret's service, as comma-separated literal `IPv4:port` pairs (TCP),
for example `192.0.2.10:443,192.0.2.11:8443`. See
[Network isolation](#6-network-isolation) for the rules. Leave it empty to allow
no external access.

#### Example: create the Secrets

```bash
oc create secret generic mcp-eval-llm-agent --namespace=mcp-eval-secrets \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<model>' \
  --from-literal=egress-endpoints='<llm-ip>:<port>'

oc create secret generic mcp-eval-llm-judge --namespace=mcp-eval-secrets \
  --from-literal=openai-api-key='<api-key>' \
  --from-literal=openai-base-url='<openai-compatible-endpoint>/v1' \
  --from-literal=anthropic-api-key='' \
  --from-literal=anthropic-base-url='' \
  --from-literal=model-name='openai:<judge-model>' \
  --from-literal=egress-endpoints=''

oc create secret generic mcp-eval-compass --namespace=mcp-eval-secrets \
  --from-literal=api-key='<compass-api-key>' \
  --from-literal=compass-url='<compass-soundcheck-url>' \
  --from-literal=egress-endpoints='<compass-ip>:<port>'

oc create secret generic mcp-eval-ca --namespace=mcp-eval-secrets \
  --from-file=ca.crt=<path-to-ca-certificate>
```

### 6. Network isolation

Run pods are isolated by three kinds of policy:

- **AdminNetworkPolicy (ANP), cluster-wide:** blocks egress from run namespaces
  into the rest of the cluster. NetworkPolicies cannot override it.
- **BaselineAdminNetworkPolicy (BANP), cluster-wide:** denies all ingress and
  egress by default.
- **NetworkPolicies, per run namespace:** `create-namespace` installs a
  default-deny policy, then opens DNS, the evaluator-to-MCP path, traffic
  between the chart pods, and the declared endpoints: the `egress-endpoints`
  key of the maintainers' [Secrets](#5-secrets), and the `backend-endpoints`,
  `openapi-endpoints`, and `oauth-endpoints` keys of
  the owner's `mcp-endpoints` Secret.

The BANP and the default-deny NetworkPolicy are two layers of the same
default; only the NetworkPolicy also blocks ingress from outside the cluster.
Server ServiceAccounts cannot change the ANP or BANP, and can create but not
change or delete NetworkPolicies. A kubeconfig holder can still add
NetworkPolicies that open external egress. That is acceptable, because owners
choose their own backends; the ANP keeps the cluster itself out of reach.

The NetworkPolicies grant access by pod label, each with the value `"true"`.
A task's Job template sets the labels for what it needs, so a new MCP evaluator
needs no change to `create-namespace`:

| Label | Grants | Set by |
|---|---|---|
| `abevalflow/mcp-server` | Ingress from MCP clients on `service-port`, traffic between chart pods, egress to `backend-endpoints` | `deploy-mcp`, on chart pods |
| `abevalflow/mcp-client` | Egress to the MCP server on `service-port` | `mcp-conformance-eval`, `mcp-behavioral-eval` |
| `abevalflow/openapi-access` | Egress to `openapi-endpoints` | `mcp-conformance-eval` |
| `abevalflow/oauth-access` | Egress to the shared HTTPS MCP endpoint in `oauth-endpoints` | `mcp-conformance-eval` |
| `abevalflow/llm-access` | Egress to the LLM endpoints | `mcp-behavioral-eval` |
| `abevalflow/compass-access` | Egress to the Compass endpoints | `publish-to-compass` |

These labels route traffic; they are not a security boundary, since the
kubeconfig holder can label their own pods.

Requirements:

- OpenShift 4.17 or later with OVN-Kubernetes.
- Only cluster-admins and server ServiceAccounts may set the `abevalflow/type`
  namespace label, which both cluster policies select on. The namespace guard
  enforces this for server ServiceAccounts.
- MCP backends must run outside the cluster, or in the run namespace itself.

Install these once:

1. **ANP.** The first rule passes DNS on to the NetworkPolicies. The others
   deny egress to every non-run namespace, to all nodes (API server, kubelets,
   routers) and to the cloud metadata address. An ANP cannot select "the same
   namespace", so traffic between run namespaces is blocked by the BANP and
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

2. **BANP.** It also covers run namespaces before their NetworkPolicies exist,
   and namespaces created without any. A cluster has at most one BANP, named
   `default`. If yours already exists, add these rules only if its subject
   selects just run namespaces, and place them before any Allow rule that
   matches the same traffic. Otherwise, run namespaces created without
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
   to host-network pods, so this rejects them in run namespaces. It also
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
   ```

## Onboarding an MCP server

For each MCP server:

1. **Create the server's ServiceAccount and a kubeconfig for it.** The
   ServiceAccount gets its base permissions from the [setup](#target-cluster-setup).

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
   ```

2. **Hand the kubeconfig to the MCP server owners.** They store it as the Secret
   `mcp-eval-<mcp-server-name>-kubeconfig` in their Konflux tenant namespace, as
   described in the user guide.
3. **Provision the tool-check Secret.** Store the owner's `cases.yaml` in a
   per-server Secret in `mcp-eval-secrets` on the target cluster by default.
   Grant `get` on that Secret to the server's ServiceAccount using a namespaced
   Role with the Secret's name in `resourceNames`. Give the owner the Secret
   name and any namespace override for the
   [shared onboarding parameters](mcp-evaluation-usage.md#4-conformance-inputs).
4. **Point the owners to the
   [user guide prerequisites](mcp-evaluation-usage.md#prerequisites)** for
   everything else they must set up.

## Operations

### Find or remove leftover namespaces

`teardown-namespace` runs in the `finally` block, but a cancelled or crashed
PipelineRun can leave a namespace behind. Per-run namespaces are labeled:

```bash
oc get namespaces -l abevalflow/type=mcp-eval                # all servers
oc get namespaces -l abevalflow/server=<mcp-server-name>   # one server only
oc delete namespace <mcp-eval-...>                         # remove one
```

### Rotate a credential

Replace the Secret in `mcp-eval-secrets` (`oc create secret ... --dry-run=client -o yaml | oc apply -f -`).
Per-run namespaces copy credentials at run time, so the next run picks up the
new value; no pipeline change is needed.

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
```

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
