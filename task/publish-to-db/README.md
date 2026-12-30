# publish-to-db task

Stores MCP check results from shared workspace reports in PostgreSQL. Each row
includes the run metadata and is keyed by `(run_uid, phase, check_id)`. Retries
keep existing rows and insert any new check keys. The PipelineRun name is
stored in `run_id` for lookup.

Have the destination database owner apply
[sql/001_create_mcp_tables.sql](sql/001_create_mcp_tables.sql) once through
that database's migration process before enabling the Task. For production,
the destination is the existing `ai5-evaluation` database.

The role in `database-url` needs `CONNECT` on the database, `USAGE` on
`public`, `INSERT` on `mcp_check_results`, and `SELECT` on its three key columns
for the conflict check.

## Stored data

`mcp_evaluations` returns one row per run with stored checks. Its evaluation
status is `fail` if any check fails and `pass` otherwise.
`mcp_evaluation_history` adds an `is_latest` flag per component name and Git URL,
ordered by `started_at`, `run_id`, and UID. `latest_mcp_evaluations` returns the
rows marked latest.
`started_at` is the PipelineRun's `status.startTime`.

`mcp_phase_rollups` counts checks by status per run and phase. Its `passed` flag
is true when every evaluated check passed, false when any failed, and NULL when
all checks were unevaluated. This flag is calculated from checks. Phase report
JSON and the producer's phase verdict are discarded after processing. A phase
or run with no stored checks has no row in these views.

To correlate results with Compass, the task stores the identifiers taken from
the generated fact files:

- `mcp_check_results.fact_ref`: the `factRef` generated for that check.
- `mcp_check_results.entity_ref`: the `entityRef` from the same fact.

`fact_ref` and `entity_ref` are NULL for checks that produce no fact, such as
`not_evaluated` or consumed checks. A stored identifier records the generated
fact. If `publish-to-compass` ran in dry-run mode, the fact stayed local.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | MCP evaluation image containing the database writer and Job template | `quay.io/ecosystem-appeng/konflux-skill-evaluation/ai5-evaluation-mcp-eval:0.1` | false |
| summary-dir | Workspace-relative directory containing phase summary JSON files | `reports` | false |
| facts-dir | Workspace-relative directory containing generated Compass fact files | `facts` | false |
| scorecard-config | Scorecard YAML filename in `/opt/config`. Use the same scorecard as `generate-compass-facts`. | `scorecard.yaml` | false |
| report-schema | Phase summary JSON Schema filename in `/opt/schemas` | `mcp_eval_report_schema.json` | false |
| component-name | MCP component name from the Snapshot | | true |
| git-url | MCP component source repository URL | | true |
| commit-sha | MCP component source revision | | true |
| pipeline-run-id | Name of the evaluation PipelineRun | | true |
| namespace-name | Ephemeral namespace for the writer Job on the target cluster | | true |
| database-secret | Target-cluster Secret containing the database connection | `mcp-eval-db` | false |
| ca-secret | Name of the optional target-cluster Secret containing the DB Route certificate or issuing CA. The tunnel uses system trust if `ca.crt` is unavailable. | `mcp-eval-db-ca` | false |
| secrets-namespace | Namespace containing the database and CA Secrets on the target cluster | `mcp-eval-secrets` | false |
| job-timeout | Timeout in seconds for the writer Job | `300` | false |
| job-template | Path to the Job template relative to the Task directory in the image | `templates/publish-to-db-job.yaml` | false |

## Results

This task declares no Tekton results. It fails if no phase summaries are found
or if the database write fails.

## Workspaces

| name | description |
|---|---|
| reports | Pipeline workspace shared with `generate-compass-facts`, containing phase reports in `reports/` and generated facts in `facts/`. |
| target-kubeconfig | Credentials for the target cluster in a file named `kubeconfig`. |

Each file in `summary-dir` must satisfy the MCP phase summary JSON schema.
The task reads the phase name from the report and rejects duplicate phases.
The source of each check comes from the report and is NULL when absent.

Each `factRef` must match a stored check through the scorecard.

## Secrets

| Secret (param) | Keys | Source | Purpose |
|---|---|---|---|
| `database-secret` | `database-url`, `egress-endpoints` for `create-namespace`, optional `database-tls-route-host` | `secrets-namespace` on the target cluster | Connect to PostgreSQL. |
| `ca-secret` | `ca.crt` | `secrets-namespace` on the target cluster | Trust the DB Route certificate when using the TLS tunnel. |

Use the `postgresql+psycopg://` URL scheme for `database-url`.

When `database-tls-route-host` is present, the writer Job opens a local TLS
tunnel to port 443 and `database-url` must use `127.0.0.1:5432`. The tunnel
verifies the Route certificate and hostname. For a private CA or self-signed
certificate, provide its trusted PEM in the `ca-secret` as `ca.crt`.

Pass the same `database-secret` and `secrets-namespace` to
[`create-namespace`](../create-namespace/README.md). The DB maintainer sets
`egress-endpoints` in that Secret to the comma-separated IPv4:port pairs the
writer connects to. For a TLS Route, resolve its hostname from the target
cluster and list the Route addresses with port 443. Keep the hostname in
`database-tls-route-host` for TLS verification. The policy allows these
destinations for pods labeled `ai5-evaluation/database-access=true`.

### Future TODO

Remove the tunnel and `database-tls-route-host` once the writer can use verified
native PostgreSQL TLS through a TCP LoadBalancer or through a passthrough Route
with PostgreSQL 17+ and `sslnegotiation=direct`.

## Usage

The target-cluster credentials need read access to the source Secrets, access
to read and create copied Secrets in the ephemeral namespace, access to create
Jobs and ConfigMaps there, and access to read Job status and pod logs. The Task
copies summaries and facts into separate ConfigMaps. Each ConfigMap has a 1 MiB
limit. Namespace teardown removes the Job, ConfigMaps, and copied Secrets.

The Task's service account needs `get` access to `pipelineruns.tekton.dev` in
its namespace to read the PipelineRun's start time and UID. If needed, grant that
permission with these commands. Set both values to match the TaskRun.

```sh
TASK_NAMESPACE=your-konflux-namespace
TASK_SERVICE_ACCOUNT=your-task-service-account
kubectl -n "$TASK_NAMESPACE" create role publish-to-db-reader \
  --verb=get --resource=pipelineruns.tekton.dev
kubectl -n "$TASK_NAMESPACE" create rolebinding publish-to-db-reader \
  --role=publish-to-db-reader \
  --serviceaccount="$TASK_NAMESPACE:$TASK_SERVICE_ACCOUNT"
```

```yaml
- name: publish-to-db
  runAfter: [generate-compass-facts]
  taskRef:
    resolver: bundles
    params:
      - name: name
        value: publish-to-db
      - name: bundle
        value: quay.io/ecosystem-appeng/konflux-skill-evaluation/publish-to-db:0.1.0@sha256:7502647fed787650f5c8bcdcffe6b231671ac0b7e0589d5033db38788ec6b5c5
      - name: kind
        value: task
  params:
    - name: component-name
      value: $(tasks.parse-snapshot.results.component-name)
    - name: git-url
      value: $(tasks.parse-snapshot.results.git-url)
    - name: commit-sha
      value: $(tasks.parse-snapshot.results.git-revision)
    - name: pipeline-run-id
      value: $(context.pipelineRun.name)
    - name: namespace-name
      value: $(tasks.create-namespace.results.namespace-name)
  workspaces:
    - name: reports
      workspace: reports
    - name: target-kubeconfig
      workspace: target-kubeconfig
```
