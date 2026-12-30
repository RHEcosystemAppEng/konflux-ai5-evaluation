# Integrating MCP server evaluation into Konflux build pipelines

This guide shows how to add the MCP server evaluation tasks to the Konflux
build pipelines of an MCP server repository. The evaluation deploys the freshly
built image into a short-lived namespace on a shared test cluster, evaluates
it, and publishes the results. The MCP evaluators run on the test cluster,
under an identity owned by its maintainers, so your pipeline never sees the
evaluation credentials; it requests the evaluation and receives the results.

It covers the two Pipelines-as-Code pipelines every Konflux component has:

| Pipeline | Triggered by | Static eval | Conformance eval | Behavioral eval | Compass publishing |
|----------|--------------|-------------|------------------|-----------------|--------------------|
| [Pull-request pipeline](#pull-request-pipeline) | A pull/merge request targeting `main` | Always | Always | Only if the open PR carries the `mcpchecker` label | Always |
| [Push pipeline](#push-pipeline) | A push (merge) to `main` | Always | Always | Only if the merged PR carries the `mcpchecker` label | Always |

See [What is evaluated](#what-is-evaluated) for what each evaluation checks.

> **WARNING:** the behavioral evaluation runs the MCP server's tools against its
> backend and can be destructive. Read the
> [warning on the `mcpchecker` label](#4-repository-label-only-if-you-want-behavioral-evaluation)
> before adding the label to a pull request.

## Contents

1. [What is evaluated](#what-is-evaluated)
2. [Prerequisites](#prerequisites)
3. [Evaluation tasks and flow](#evaluation-tasks-and-flow)
4. [Network access](#network-access)
5. [Integration](#integration)
   - [Shared workspaces](#shared-workspaces)
   - [Shared tasks](#shared-tasks)
   - [Pull-request pipeline](#pull-request-pipeline)
   - [Push pipeline](#push-pipeline)
6. [Results](#results)
7. [Task parameter reference](#task-parameter-reference)
8. [Support](#support)

## What is evaluated

| Tier | MCP evaluator | Needs deployed server | Uses LLM | Checks |
|------|------|-----------------------|----------|--------|
| Static | `mcp-static-eval-oci-ta` | No | No | Secrets in source (gitleaks), user-code execution (semgrep), license compliance (licensee) |
| Conformance | `mcp-conformance-eval` | Yes | No | HTTP transport, MCP protocol, schema conformance, tool annotations, rate limiting, OpenAPI conformance |
| Behavioral | `mcp-behavioral-eval` | Yes | Yes | Tool correctness, edge-case handling, sensitive-data redaction |

## Prerequisites

Complete all of these before adding the tasks.

### 1. Konflux build pipelines

Both the pull-request and push pipelines must be the standard Konflux OCI
trusted-artifacts build (`docker-build-oci-ta`). The evaluation tasks depend on
this chain of its tasks, which must stay in place and run in this order:

```text
init → clone-repository → prefetch-dependencies → build-container → build-image-index
```

| Existing task | Used for |
|---------------|----------|
| `init` | Starts the chain; later tasks depend on it |
| `clone-repository` (`git-clone-oci-ta`) | Provides `SOURCE_ARTIFACT` (your source and Helm chart) |
| `prefetch-dependencies` | Part of the build chain between clone and build |
| `build-container` | Builds the image |
| `build-image-index` | Provides `IMAGE_URL` and `IMAGE_DIGEST` of the image to evaluate; the evaluation tasks run after it |

Any other tasks in your pipeline (security scans, tagging) are independent of
the evaluation.

### 2. Helm chart in the MCP server repository

| Requirement | Default |
|-------------|---------|
| Helm chart directory | `chart/` |
| Test values file | `values-test.yaml` |
| Image repository value key | `image.repository` |
| Image digest/ref value key | `image.ref` |
| Image pull secret value key | `imagePullSecrets[0].name` |
| Service name | `mcp-server` |
| Service port | `8080` |
| MCP endpoint path | `/mcp` |

If your chart differs from these defaults, set the matching parameters of the
tasks, listed in the [task parameter reference](#task-parameter-reference).

The image ref is passed as a bare digest (`sha256:…`), without the `@`, so
your chart must add the `@` when it builds the image name, for example
`{{ .Values.image.repository }}@{{ .Values.image.ref }}`.

The evaluation namespace is network-isolated (see [Network access](#network-access)),
so `deploy-mcp` rejects charts that:

- enable `hostNetwork`,
- define NetworkPolicies, ClusterRoles or ClusterRoleBindings,
- set reserved `abevalflow/` labels.

Helm hooks and CRD installation are disabled for the same reason.

### 3. Secrets in your Konflux tenant namespace

| Secret | Key(s) | Provided by | Purpose |
|--------|--------|-------------|---------|
| `mcp-eval-<mcp-server-name>-kubeconfig` | `kubeconfig` | [Test cluster maintainers](#support) | Credentials to access the test cluster. Specific to your MCP server: it can only create and manage namespaces for that server, so each server needs its own |
| `image-pull-secret` | `.dockerconfigjson` | You | Registry credentials to pull your MCP server image and its source artifact (both live in the component's image repository, the artifact under a `.git` tag) on the test cluster |
| `git-secret` | `password` (Git API token) | You | Git API token with read-only access to your repository's PRs/MRs, to read their labels |
| `mcp-endpoints` | `backend-endpoints`, `openapi-endpoints`, `openapi-url` (all optional) | You | External addresses your MCP server may reach during the evaluation. Without them the evaluation namespace has no external access. See [Network access](#network-access) |

Token permissions for `git-secret` (read-only is enough, the token never writes):

| Git host | Required permissions |
|----------|----------------------|
| GitHub | Fine-grained token for your repository with **Pull requests: Read** and **Contents: Read** (**Metadata: Read** is added automatically). A classic token needs the `repo` scope, which also grants write access, so prefer the fine-grained token. |
| GitLab | A project or personal access token with the `read_api` scope. |

Create the Secrets in your tenant namespace. The kubeconfig file comes from the
[maintainers](#support):

```bash
oc create secret generic mcp-eval-<mcp-server-name>-kubeconfig \
  --namespace=<your-tenant-namespace> \
  --from-file=kubeconfig=<path-to-kubeconfig>

oc create secret generic image-pull-secret \
  --namespace=<your-tenant-namespace> \
  --type=kubernetes.io/dockerconfigjson \
  --from-file=.dockerconfigjson=<path-to-dockerconfigjson>

oc create secret generic git-secret \
  --namespace=<your-tenant-namespace> \
  --from-literal=password=<git-api-token>

# Only if your MCP server calls external services (see Network access)
oc create secret generic mcp-endpoints \
  --namespace=<your-tenant-namespace> \
  --from-literal=backend-endpoints='<ip>:<port>[,<ip>:<port>]' \
  --from-literal=openapi-endpoints='<ip>:<port>[,<ip>:<port>]' \
  --from-literal=openapi-url='https://<ip>:<port>/<path>'
```

If your MCP server needs extra runtime credentials (for example backend API
keys), create them in the same namespace and list their names, comma
separated, in the `credentials-secrets` param of `deploy-mcp`.

### 4. Repository label (only if you want behavioral evaluation)

Create a label named `mcpchecker` in your Git repository. Add it to a pull
request to turn on behavioral evaluation for that PR and for the push after it
merges.

> **WARNING: the behavioral evaluation can be destructive.** Adding the
> `mcpchecker` label runs the behavioral MCP evaluator, which exercises all of the
> MCP server's tools using prompts written by an agent. Some tools can change
> the systems they act on, in unexpected and possibly destructive ways.
>
> Add the label only when you are sure of the
> impact this evaluation will have. Before you add it, make sure the MCP server
> is configured to reach a test or dummy backend endpoint, never a production
> one.

## Evaluation tasks and flow

### Tasks

**Evaluation tasks**

| Task | Description |
|------|-------------|
| `request-mcp-evaluation` | Asks the test cluster to run the MCP evaluators against your deployed server, waits for them and brings their facts and reports back to your pipeline. The behavioral MCP evaluator runs only when the PR carries the `mcpchecker` label. The facts are published to Compass on every run. |

**Publishing tasks**

| Task | Description |
|------|-------------|
| `publish-to-oci` | Attaches the report and fact files to the built OCI image. |

**Supporting tasks**

| Task | Description |
|------|-------------|
| `check-pr-label` | Looks up the `mcpchecker` label on the PR. |
| `create-namespace` | Creates a new temporary namespace for the mcp evaluation run on the test cluster. |
| `deploy-mcp` | Installs your Helm chart with the built image into that namespace. |
| `teardown-namespace` | Cleanup: deletes that namespace on the test cluster. |

### Flow

```mermaid
flowchart TD
    build[build-image-index<br/>existing] --> createNs[create-namespace]
    build --> checkLabel[check-pr-label]

    createNs --> deploy[deploy-mcp]
    deploy --> request[request-mcp-evaluation<br/>MCP evaluators on the test cluster]
    checkLabel -->|has-label| request

    request --> publishOci[publish-to-oci]

    createNs -.->|finally| teardown[teardown-namespace]
```

### Execution order

Tasks in the same step run in parallel.

| Step | Tasks |
|------|-------|
| 1 | `check-pr-label`, `create-namespace` |
| 2 | `deploy-mcp` |
| 3 | `request-mcp-evaluation` (waits until the MCP server is ready, runs the MCP evaluators and publishes the facts to Compass) |
| 4 | `publish-to-oci` |
| finally | `teardown-namespace` (runs even if the pipeline failed) |

## Network access

Each evaluation runs in an isolated namespace. Your MCP server can make
outgoing connections only to DNS, to the other pods of its chart, and to the
backends you declare. Only the MCP evaluators and the chart's own pods can
connect to it. Declare what your server needs in the
optional `mcp-endpoints` Secret in your tenant namespace:

| Key | Declare it when | Example |
|-----|-----------------|---------|
| `backend-endpoints` | Your MCP server calls a backend outside the cluster. | `192.0.2.10:443` |
| `openapi-endpoints` | Your OpenAPI spec is hosted outside the MCP server's own Service. A spec served by the MCP Service needs no entry. | `192.0.2.20:443` |
| `openapi-url` | Your OpenAPI spec is hosted outside the MCP server's own Service. Use the address from `openapi-endpoints`, since the evaluator can reach nothing else. Empty probes well-known paths on the server root (a server publishing no contract fails the check). | `https://192.0.2.20:443/openapi.json` |

`backend-endpoints` and `openapi-endpoints` hold comma-separated, literal `IPv4:port` pairs (TCP), for example
`192.0.2.10:443,192.0.2.11:8443`. Resolve hostnames yourself, using the target
cluster's DNS, before the run. The address and port must be the final
destination (after any Kubernetes Service translation) and must stay valid for
the whole run. A missing or empty key adds no external access. The MCP server
can keep using hostnames in its configuration, since DNS is allowed.

**WARNING:** Point the backends at test or dummy endpoints, never production (see the
[warning above](#4-repository-label-only-if-you-want-behavioral-evaluation)).

If a tool call fails to reach its backend during evaluation, check that the
address is listed in `backend-endpoints` and still current.

## Integration

Add the tasks to each PipelineRun file in `.tekton/`. The shared workspaces and shared tasks are the same in both pipelines; the pull-request and push sections cover only what differs.

### Shared workspaces

Both PipelineRun files use the same two workspaces. Add the following
workspaces to your pipeline.

Declare under `pipelineSpec.workspaces`:

```yaml
- name: mcp-eval
  description: Persistent storage for MCP evaluation reports.
- name: target-kubeconfig
  description: Kubeconfig Secret for the remote target cluster.
```

Bind under `spec.workspaces`:

```yaml
- name: mcp-eval
  volumeClaimTemplate:
    spec:
      accessModes:
      - ReadWriteOnce
      resources:
        requests:
          storage: 1Gi
- name: target-kubeconfig
  secret:
    secretName: mcp-eval-<mcp-server-name>-kubeconfig
```

Set the PipelineRun's own timeout under `spec`, longer than the
`request-mcp-evaluation` task's `timeout` (3h30m):

```yaml
timeouts:
  pipeline: 4h
```

### Shared tasks

Add these under `pipelineSpec.tasks`, after the existing build tasks. The
YAML is identical for the pull-request and push pipelines.

The MCP server's name is its repository name in Konflux, `{{repo_name}}`. The tasks
call it `component-name`, so pass `{{repo_name}}` to every `component-name`
parameter. The test cluster accepts the evaluation request only if
`component-name` matches the server your kubeconfig was issued for. It is
also the component name the facts are published under in Compass.

```yaml
- name: create-namespace
  runAfter: [build-image-index]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: create-namespace
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/create-namespace:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: component-name
    value: '{{repo_name}}'
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig

- name: deploy-mcp
  runAfter: [create-namespace]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: deploy-mcp-oci-ta
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/deploy-mcp-oci-ta:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: SOURCE_ARTIFACT
    value: $(tasks.clone-repository.results.SOURCE_ARTIFACT)
  - name: component-image
    value: $(tasks.build-image-index.results.IMAGE_URL)@$(tasks.build-image-index.results.IMAGE_DIGEST)
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig

- name: request-mcp-evaluation
  runAfter: [deploy-mcp, check-pr-label]
  # Longer than the runner's 3h pipeline timeout
  timeout: 3h30m
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: request-mcp-evaluation
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/request-mcp-evaluation:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: component-name
    value: '{{repo_name}}'
  - name: server-namespace
    value: $(tasks.create-namespace.results.namespace-name)
  - name: pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: SOURCE_ARTIFACT
    value: $(tasks.clone-repository.results.SOURCE_ARTIFACT)
  - name: has-mcpchecker-label
    value: $(tasks.check-pr-label.results.has-label)
  workspaces:
  - name: reports
    workspace: mcp-eval
  - name: target-kubeconfig
    workspace: target-kubeconfig

- name: publish-to-oci
  runAfter: [request-mcp-evaluation]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: publish-to-oci
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/publish-to-oci:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: image-url
    value: $(tasks.build-image-index.results.IMAGE_URL)
  - name: image-digest
    value: $(tasks.build-image-index.results.IMAGE_DIGEST)
  - name: revision
    value: $(params.revision)
  workspaces:
  - name: reports
    workspace: mcp-eval
```

`request-mcp-evaluation` uses `check-pr-label` from the pull-request or push
section below. The MCP evaluators publish the facts to Compass on every run;
there is nothing to switch on. Keep the task's `timeout` longer than the
runner's 3h pipeline timeout, and the PipelineRun's own timeout
(`spec.timeouts.pipeline`, see [Shared workspaces](#shared-workspaces)) longer
still, otherwise Tekton stops the task before the results come back.

Add under `pipelineSpec.finally`:

```yaml
- name: teardown-namespace
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: teardown-namespace
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/teardown-namespace:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: namespace-name
    value: $(tasks.create-namespace.results.namespace-name)
  workspaces:
  - name: target-kubeconfig
    workspace: target-kubeconfig
```

### Pull-request pipeline

File: `.tekton/<component>-pull-request.yaml`.

Add all [shared tasks](#shared-tasks), plus `check-pr-label`.
The label is looked up on the pull request by its number:

```yaml
- name: check-pr-label
  runAfter: [build-image-index]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: check-pr-label
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/check-pr-label:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: git-url
    value: $(params.git-url)
  - name: target-label
    value: "mcpchecker"
  - name: pr-number
    value: '{{pull_request_number}}'
```

### Push pipeline

File: `.tekton/<component>-push.yaml`.

Add all [shared tasks](#shared-tasks), plus `check-pr-label`. A
push has no PR number, so the label is looked up on the **merged** PR/MR that
produced the pushed revision. A push with no associated PR/MR (a direct push
to `main`) fails `check-pr-label`, and with it the PipelineRun.

```yaml
- name: check-pr-label
  runAfter: [build-image-index]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: check-pr-label
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/check-pr-label:0.1.0@sha256:<digest>
    - name: kind
      value: task
  params:
  - name: git-url
    value: $(params.git-url)
  - name: git-revision
    value: $(params.revision)
  - name: target-label
    value: "mcpchecker"
  - name: pr-status-is
    value: merged
```

## Results

`request-mcp-evaluation` does **not** fail when a check fails; a green
PipelineRun does not mean the server passed. It fails only when the MCP
evaluators cannot run, for example when the server never becomes ready, and
then prints the reason and the error of the step that failed. The
verdicts are published to:

| Where | What | Produced by |
|-------|------|-------------|
| OCI built image attestation | `reports.tar.gz` evidence artifact (artifact type `application/vnd.agentic-eval.mcp-reports.v1`) containing `summary.json` (overview and verdicts), `reports/` (`static-eval-summary.json`, `conformance-eval-summary.json`, `behavioral-eval-summary.json` when behavioral ran) and `facts/` (Compass fact files). Its digest is in the `report-referrer` result. | `publish-to-oci` |
| Compass SoundCheck | Check results for your component, on every run (pull request and push); the latest run wins | `request-mcp-evaluation` (published by the MCP evaluators on the test cluster) |

To see the files saved in the evidence artifact attached to an image, download
it by its digest using the ORAS CLI. If you do not have ORAS, follow the
[installation guide](https://oras.land/docs/installation).

```bash
oras discover <image-url>@<image-digest>
oras pull <image-url>@<referrer-digest>
```

## Task parameter reference

Optional task parameters for adapting the evaluation to your repository. You
only need them if your setup differs from the defaults, for example a different
chart location, service port or MCP endpoint path. Add them under the
`params` of the matching task in the snippets above. If you leave them out, the
defaults in the table apply.

| Task | Parameter | Default | Purpose |
|------|-----------|---------|---------|
| `create-namespace` | `service-port` | `8080` | Port the MCP evaluators use to reach your server. Set the same value as `service-port` on `deploy-mcp-oci-ta` and `request-mcp-evaluation` |
| | `mcp-endpoints` | `mcp-endpoints` | Name of your endpoint Secret (see [Network access](#network-access)). Set the same value on `request-mcp-evaluation` |
| | `image-pull-secret` | `image-pull-secret` | Name of the image pull Secret. The runner can read the Secret under this name only; pass the same name on `deploy-mcp-oci-ta` and `request-mcp-evaluation` |
| `deploy-mcp-oci-ta` | `helm-chart-path` | `chart` | Chart directory |
| | `values-test-path` | `values-test.yaml` | Test values file |
| | `repo-subdir` | `.` | Subdirectory containing the chart, for monorepos |
| | `image-helm-key` | `image.repository` | Chart value for the image repository |
| | `image-ref-helm-key` | `image.ref` | Chart value for the image digest/ref |
| | `image-pull-secret` | `image-pull-secret` | Name of the image pull Secret; set the same value as `image-pull-secret` on `create-namespace` and `request-mcp-evaluation` |
| | `image-pull-secret-helm-key` | `imagePullSecrets[0].name` | Chart value for the image pull Secret name |
| | `service-name` / `service-port` | `mcp-server` / `8080` | Service of the deployed server |
| `request-mcp-evaluation` | `service-name` / `service-port` | `mcp-server` / `8080` | Service of the deployed server |
| | `mcp-path` | `/mcp` | MCP endpoint path |
| | `mcp-endpoints` | `mcp-endpoints` | Name of your endpoint Secret; its `openapi-endpoints` key is read here (see [Network access](#network-access)) |
| `check-pr-label` | `git-token-secret-name` / `git-token-secret-key` | `git-secret` / `password` | Secret holding the Git API token |

## Support

To receive the kubeconfig file and to be onboarded, contact the maintainers on
the Slack channel **#forum-ai5-marketplace**. Use the same channel for help with
the test cluster or the evaluation tasks.
