# publish-to-db task

Stores MCP evaluation phase summaries and their checks in PostgreSQL. The task
reads the summary files from a shared workspace and uses the PipelineRun name
as the unique evaluation ID. Repeating a run does not insert duplicate rows.

Have the destination database owner apply
[sql/001_create_mcp_tables.sql](sql/001_create_mcp_tables.sql) once through
that database's migration process before enabling the Task. For production,
the destination is the existing `abevalflow` database.

The role in `database-url` needs `CONNECT` on the database, `USAGE` on
`public`, `INSERT` on all four MCP tables, and `SELECT` on
`mcp_components` and `mcp_evaluations`.

## Stored data

Every run adds new rows; earlier runs are kept as history. The
`latest_mcp_evaluations` view returns the most recently started evaluation for
each component, whatever its status, ordered by `started_at` and then `run_id`.
`started_at` is the PipelineRun's `status.startTime`; `stored_at` is the database
insertion time.

The `mcp_evaluation_history` view returns all evaluations with a calculated
`is_latest` flag per component, using the same ordering as the latest view.

To correlate results with Compass, the task stores the identifiers taken from
the generated fact files:

- `mcp_evaluations.entity_ref`: the `entityRef` used for that run.
- `mcp_check_results.fact_ref`: the `factRef` generated for that check.

`fact_ref` is NULL for checks that produce no fact, such as `not_evaluated` or
consumed checks. A stored identifier does not prove that the fact was
published; `publish-to-compass` may have run in dry-run mode.

## Parameters

| name | description | default value | required |
|---|---|---|---|
| mcp-eval-image | MCP evaluation image containing the database writer | | true |
| summary-dir | Workspace-relative directory containing phase summary JSON files | `reports` | false |
| facts-dir | Workspace-relative directory containing generated Compass fact files | `facts` | false |
| scorecard-config | Scorecard path relative to the generate-compass-facts module; use the same value as that Task | `config/scorecard.yaml` | false |
| component-name | MCP component name from the Snapshot | | true |
| git-url | MCP component source repository URL | | true |
| commit-sha | MCP component source revision | | true |
| pipeline-run-id | Name of the evaluation PipelineRun | | true |
| database-secret | Secret containing the database connection | | true |
| ca-bundle-configmap | Optional ConfigMap with trusted certificates at `ca-bundle.crt` | `trusted-ca-bundle` | false |
| insecure-ssl | Skip certificate and hostname verification for the DB Route | `false` | false |

## Results

This task declares no Tekton results. It fails if no phase summaries are found
or if the database write fails.

## Workspaces

| name | description |
|---|---|
| reports | Pipeline workspace shared with `generate-compass-facts`, containing `reports/<phase>-summary.json` and the generated `facts/` directory. |

The supported phases are `static-eval`, `conformance-eval`, and optional
`behavioral-eval`. Each summary contains a `checks` array. Missing optional
phases are omitted; a run with no summaries fails. The task also fails if the
fact files contain more than one `entityRef`, or a `factRef` that does not
match a stored check through the scorecard.

## Secrets

| Secret (param) | Keys | Source | Purpose |
|---|---|---|---|
| `database-secret` | `database-url`, optional `database-tls-route-host` | Konflux namespace running the Task | Connect to PostgreSQL. |

Use the `postgresql+psycopg://` URL scheme for `database-url`.

When `database-tls-route-host` is present, the Task opens a local TLS tunnel
to port 443 and `database-url` must use `127.0.0.1:5432`. The tunnel verifies
the Route's certificate and hostname. For a private CA or self-signed
certificate, provide its trusted PEM in the ConfigMap as `ca-bundle.crt`.
Set `insecure-ssl` to `"true"` to opt out of verification.

## Usage

The evaluator image must include this task's writer script. Publish the task
bundle and pin its digest before using it in a production PipelineRun.

The Task's service account needs `get` access to `pipelineruns.tekton.dev` in
its namespace to read the PipelineRun's start time. If needed, grant that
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
        value: quay.io/ecosystem-appeng/konflux-skill-evaluation/publish-to-db:0.1.0
      - name: kind
        value: task
  params:
    - name: mcp-eval-image
      value: $(params.MCP_EVAL_IMAGE)
    - name: facts-dir
      value: $(tasks.generate-compass-facts.results.facts-dir)
    - name: component-name
      value: $(tasks.parse-snapshot.results.component-name)
    - name: git-url
      value: $(tasks.parse-snapshot.results.git-url)
    - name: commit-sha
      value: $(tasks.parse-snapshot.results.git-revision)
    - name: pipeline-run-id
      value: $(context.pipelineRun.name)
    - name: database-secret
      value: $(params.MCP_DB_SECRET)
  workspaces:
    - name: reports
      workspace: reports
```
