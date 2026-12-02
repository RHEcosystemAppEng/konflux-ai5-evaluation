# publish-to-oci

Attaches curated MCP evaluation evidence to the built component image as an
OCI referrer: a bounded, self-describing package bound to the exact image
digest — not the raw evaluation workspace.

## What goes into the referrer

The attached `reports.tar.gz` contains:

| Path | Contents |
|---|---|
| `summary.json` | Generated manifest: image URL, image digest, revision, and an inventory of every report and facts file with its path and, when the file carries one, its verdict (`phase`, `passed`). Single entry point for consumers. |
| `facts/` | Compass facts and plugin context from the shared mcp-eval workspace. |
| `reports/` | Final evaluation summaries (static, conformance, behavioral). |

Explicitly excluded, mirroring `aeh-skill-eval`'s split between curated
evidence and run detail:

- `results/` — raw collected output (mcpchecker logs, job results). Use the
  PostgreSQL/S3 persistence path if this detail must be durable.
- Job specifications (`mcp-behavioral-eval-job.yaml`, `conformance-eval-job/`)
  and other pipeline internals.

## Steps

1. `build-manifest` — inventories whatever the evaluation tasks actually
   wrote, generates `summary.json`, and packages whichever of `facts/` and
   `reports/` exist, plus the manifest, into `reports.tar.gz`. In pipelines
   that do not run `generate-compass-facts`, `facts/` is absent and only the
   reports are published. `summary.json` is best effort: every file is listed
   by path, and a verdict is added only when the file has the expected shape
   (`phase`/`passed` as JSON booleans for eval summaries, `passed` for
   Compass fact files, where a multi-fact file passes only if all its facts
   pass). Non-JSON or unexpected files are listed path-only and never fail
   the task. The task does not hardcode which reports must exist, so the
   evaluation chain can evolve without changes here.
2. `attach-evidence` — resolves Konflux registry credentials with
   `select-oci-auth` and attaches the archive with `oras attach` under
   artifact type `application/vnd.agentic-eval.mcp-reports.v1`. The referrer
   digest is emitted as the `report-referrer` result for digest pinning.
   This step requires registry credentials and a reachable registry.

## Parameters

| Parameter | Default | Purpose |
|---|---|---|
| `image-url` | `Required` | Built component image repository for evidence attachment. |
| `image-digest` | `Required` | Built component image digest for evidence attachment. |
| `revision` | `Required` | Evaluated source commit SHA recorded in the manifest. |
| `artifact-type` | `application/vnd.agentic-eval.mcp-reports.v1` | OCI referrer artifact type. Keep the `.v1` suffix for format evolution. |

## Results and workspaces

| Result | Meaning |
|---|---|
| `report-referrer` | Object `{uri,digest}` identifying the attached OCI referrer. |
| `evidence-manifest` | Workspace-relative path to the generated `summary.json`. |

The `reports` workspace is the shared mcp-eval workspace written by
`mcp-static-eval`, `mcp-conformance-eval`, `mcp-behavioral-eval`, and the
facts tasks. The task never writes evaluation content; it only adds
`summary.json` and `reports.tar.gz`.

## Usage

Run after the evaluation tasks and `build-image-index` (the subject digest
must exist in the registry). No label gate is needed: the static,
conformance, and facts tasks run unconditionally, so the evidence
workspace is always populated, and the manifest simply inventories
whatever is present — on PRs without the behavioral-eval label, the
behavioral summary is absent and the rest is still attached:

```yaml
- name: publish-to-oci
  runAfter:
    - generate-compass-facts
    - build-image-index
  taskRef:
    resolver: bundles
    params:
      - name: name
        value: publish-to-oci
      - name: bundle
        value: $(params.evidence-task-bundle)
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

Consumers can list the referrer with
`oras discover "${IMAGE_URL}@${IMAGE_DIGEST}"`, pull it with `oras pull`, and
read `summary.json` first to learn what was evaluated against which image and
which reports to inspect.

## Tests

The task test runs the real task end to end, including the attach step.
`tests/pre-apply-task-hook.sh` deploys a mock OCI registry (zot) with a
self-signed TLS certificate into the test namespace; the test's nested
PipelineRun places the matching CA on the shared workspace (mounted in
every step of the task) and points the task's `SSL_CERT_FILE` at it
through `podTemplate` env, a run-level Tekton override, so the task itself
is applied and executed unmodified. The test seeds an evidence
workspace and a subject image, runs `publish-to-oci`, and verifies that the
attached referrer is discoverable from the subject with the expected
artifact type and the digest reported in `report-referrer`, and that the
pulled tarball contains the manifest and curated evidence but not raw
`results/`. The credential path (`select-oci-auth` with a real Konflux
dockercfg) remains exercisable only in real pipelines.
