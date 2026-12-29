# publish-to-compass task

Publishes pre-built fact payload JSON files to Compass SoundCheck. The task
mounts the fact files through a temporary ConfigMap and runs the publisher in
the TaskRun's own namespace. The ConfigMap and then the publisher Job are
created with `oc create` and generated names (`mcp-eval-facts-<suffix>`,
`publish-to-compass-<suffix>`); the Job mounts the ConfigMap by its generated
name, and the task deletes both when it ends. The publisher pod
runs as the namespace's `default` ServiceAccount and
carries the labels `abevalflow/runner-eval=true`, `abevalflow/run=<runner-pipeline-run-uid>`,
`abevalflow/server=<component-name>`,
`abevalflow/server-pipeline-run-uid=<server-pipeline-run-uid>` and
`abevalflow/compass-access=true`. The Job and the facts ConfigMap carry
`abevalflow/run`, `abevalflow/server` and
`abevalflow/server-pipeline-run-uid` too.

`oc` uses the TaskRun's in-cluster ServiceAccount, which needs to create
ConfigMaps and Jobs and read pods and pod logs in its own namespace.

The task owns its Compass fact validator; the fact schema
comes from the shared `/opt/schemas` in the image. The task does not import
generation code. Publishing defaults to dry-run
mode.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | Image containing the publisher code and Job template | `quay.io/ecosystem-appeng/konflux-skill-evaluation/abevalflow-mcp-eval:0.1` | false |
| facts-dir | Workspace-relative directory containing fact payload JSON files | `facts` | false |
| fact-schema | Compass fact JSON Schema filename in `/opt/schemas` | `compass_fact_schema.json` | false |
| compass-secret | Secret containing `api-key` and `compass-url` | `mcp-eval-compass` | false |
| ca-secret | Secret containing `ca.crt` for internal Compass endpoints; optional at runtime | `mcp-eval-ca` | false |
| dry-run | Set to `false` to publish; otherwise only report intended POSTs | `true` | false |
| job-timeout | Publisher Job timeout in seconds | `120` | false |
| job-template | Publisher Job template path inside the image | `/opt/templates/mcp-compass-publish-job.yaml` | false |
| runner-pipeline-run-uid | Run identifier set as the `abevalflow/run` label on the publisher Job, its pod and the facts ConfigMap; lowercase DNS label, at most 63 characters | | true |
| component-name | MCP server name, set as the `abevalflow/server` label on the same objects; lowercase DNS label, at most 63 characters | | true |
| server-pipeline-run-uid | UID of the MCP owner's PipelineRun that requested the evaluation, set as the `abevalflow/server-pipeline-run-uid` label on the same objects; lowercase DNS label, at most 63 characters | | true |

## Results

| name | description |
|---|---|
| publish-status | One of `dry-run`, `published`, `failed`, or `skipped`. |

## Workspaces

| name | description |
|---|---|
| reports | Shared workspace containing generated fact files. |

## Secrets

| Secret (param) | Keys | Purpose |
|---|---|---|
| `compass-secret` | `api-key`, `compass-url` | Authenticates to Compass and sets the Compass URL facts are posted to. |
| `ca-secret` | `ca.crt` | Optional CA certificate for internal Compass endpoints. |

## Usage

```yaml
- name: publish-to-compass
  runAfter: [generate-compass-facts]
  taskRef:
    resolver: bundles
    params:
    - name: name
      value: publish-to-compass
    - name: bundle
      value: quay.io/ecosystem-appeng/konflux-skill-evaluation/publish-to-compass:0.1.0@sha256:af3e972c91a8caa9b950d780f12940aa5f716cf44b9e5406f26727164e8ad511
    - name: kind
      value: task
  params:
  - name: runner-pipeline-run-uid
    value: $(context.pipelineRun.uid)
  - name: component-name
    value: $(params.component-name)
  - name: server-pipeline-run-uid
    value: $(params.pipeline-run-uid)
  workspaces:
  - name: reports
    workspace: shared-workspace
```
