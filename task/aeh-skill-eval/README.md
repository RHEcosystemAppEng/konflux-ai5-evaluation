# aeh-skill-eval

Version 4.0.0 evaluates an explicit array of skills through one installed
`abeval batch` invocation. The CLI runs the existing single-skill workflow in
sequence; configured plugin trees, MCP fixtures, tiers, policy, reporting, and
PostgreSQL and S3 persistence are supported. Compass publication belongs in
post-build integration after attestation verification. Separate pipeline runs may run
concurrently. An empty list is a successful no-op.

When upgrading from 3.1.0, remove `compass` from `persist` and drop the evaluator's `compass-secret` and `compass-token-key` inputs. The post-build publisher receives its own credentials. [Inspect the consuming bundle](../../docs/build-and-update.md#inspect-a-consumers-bundles)

## Steps

1. Retrieve the trusted source artifact once.
2. Run `abeval batch`, retaining its manifest and every skill's evidence even
   when one skill fails. Only timed-out AEH arms are retried (default one retry).
3. Package the batch manifest and per-skill reports through `batch-package`.
4. Attach one OCI archive to the component digest using Konflux registry auth
   and the existing task-runner/ORAS image.
5. Validate evidence and emit bounded aggregate results with `batch-results`,
   then fail when static or required-publication gates fail. Tier 2 is informational.

Timeout retries stop the local process group and await cleanup of that
invocation's recorded trial pods before starting another attempt. Other pipeline
runs' pods are never swept. Unconfirmed cleanup prevents further batch trials.
No shell skill loop, new controller, queue, or whole-batch automatic retry is used.

## Parameters

For a per-plugin Component, use the entire `SCRIPT_OUTPUT_ARRAY` inventory emitted by
the official `run-script-oci-ta` preparation step and set `component-manifest` to
`.konflux/package/manifest.json`. This verifies complete plugin coverage before
attaching OCI evidence. An explicit evaluation image containing CLI 0.6.0 or
newer is required; pin it by digest in consuming pipelines.

| Parameter | Default | Purpose |
|---|---|---|
| `changed-skills` | `[]` | Ordered skill identifiers from the prepared plugin inventory. An empty list is a successful no-op. |
| `submission-revision` | `Required` | Evaluated source commit SHA. |
| `source-artifact` | `Required` | Trusted source artifact for the evaluated revision. |
| `evaluation-image` | `Required` | Digest-pinned CLI 0.6.0+ image with both scanners, unchanged AEH runtime, model clients, and storage clients. |
| `component-manifest` | `Disabled` | Trusted-source-relative package manifest for complete plugin evidence. |
| `tiers` | `1` | Evaluation tiers passed directly to the CLI: 1, 2, or 1,2. |
| `n-concurrent` | `1` | Maximum AEH trial cases run concurrently by the CLI. |
| `aeh-image` | `quay.io/ecosystem-appeng/agent-eval-harness:v1.0.2-trial@sha256:374b28704de8562ae2d6130d84d8d33d99db7dfe9680315034b10db5308cc983` | Trial image pullable by the workload cluster; used for Tier 2. |
| `persist` | `Disabled` | Optional PostgreSQL and S3 persistence. OCI evidence attachment is controlled by image-url and image-digest. |
| `persistence-required` | `true` | Treat selected publication failures as errors. |
| `image-url` | `Disabled` | Built component image repository for OCI report attachment. |
| `image-digest` | `Disabled` | Built component image digest for OCI report attachment. |
| `llm-secret` | `llm-credentials` | Konflux Secret containing api-key for local review and suite-level judging. |
| `llm-api-base` | `Disabled` | OpenAI-compatible review and judge endpoint, normally ending in /v1. |
| `llm-model` | `gemini-2.5-flash` | Submission and optional skill review model. |
| `agent-api-base` | `Disabled` | Agent provider endpoint; for Claude through LiteLLM use the gateway root. |
| `skill-review` | `false` | Enable advisory LLM skill review for every leg. |
| `insecure-ssl` | `false` | Opt in to the internal endpoint TLS bypass for evaluations and the database route. Kubernetes API verification is unchanged; S3 has its own Secret setting. |
| `submission-review` | `auto` | auto honors submission metadata; also accepts on or off. |
| `continue-on-tier1-failure` | `false` | Run selected trials despite blocking static findings. |
| `aeh-model-override` | `Disabled` | Override submission agent model. |
| `aeh-judge-model-override` | `Disabled` | Override submission judge model. |
| `aeh-kubeconfig-secret` | `agentic-plugins-konflux-sa-kubeconfig` | Konflux Secret containing workload kubeconfig under key kubeconfig. |
| `workload-namespace` | `agentic-plugins-evaluation` | Namespace on the workload cluster. |
| `workload-credentials-secret` | `llm-credentials` | Existing workload Secret with native provider SDK environment keys. |
| `workload-service-account` | `Disabled` | Trial service account; empty uses native AEH defaults. |
| `database-secret` | `ab-eval-db-credentials` | Konflux Secret with database-url and optional database-tls-route-host. |
| `s3-secret` | `minio-credentials` | Konflux Secret with endpoint-url, root-user, root-password, optional insecure-skip-tls-verify. |
| `s3-bucket` | `ab-eval-reports` | S3 publication bucket. |
| `ca-bundle-configmap` | `trusted-ca-bundle` | Optional Konflux ConfigMap with trusted CA bundle at ca-bundle.crt. |
| `otel-exporter-endpoint` | `Disabled` | Optional OTLP/gRPC collector endpoint. |
| `command-timeout` | `7200` | Timeout in seconds for each external AEH command. |
| `timeout-retries` | `1` | Additional attempts for a timed-out AEH arm; 0-5, never retry verdict failures. |
| `fail-on-non-success` | `true` | Fail after emission when static or required-publication gates fail. |

### Model configuration in v5.2

The evaluator reads trial and LLM judge models and effort from the submission's control and treatment YAML. Leave the Task's model overrides empty to use those settings. The reference rh-sre push uses `llm-model` for GLM advisory reviews and configures DeepSeek separately for Tier 2 trials and judges. [Consumer wiring and image pins](../../docs/onboarding.md#1-inspect-the-actual-consumer)

## Results and workspaces

| Result | Meaning |
|---|---|
| `TEST_OUTPUT` | Standard Konflux Tier 1 result. |
| `IMAGES_PROCESSED` | Standard pullspec and digest coverage. |
| `PLUGIN_EVALUATION` | Compact component identity, policy scores, and the digest of the full evaluator facts in the OCI report; empty for legacy batches. |
| `TEST_OUTPUT_TIER_A` | Aggregate static result; unrequested tiers are excluded. |
| `TEST_OUTPUT_TIER_B` | Aggregate informational trial result. |
| `TEST_OUTPUT_PUBLICATION` | Aggregate application publication plus required OCI attachment. |
| `batch-manifest` | Workspace-relative path to validated `summary.json`. |
| `skill-reports-ARTIFACT_OUTPUTS` | Batch OCI referrer `{uri,digest}`; empty when not requested. |

The `source` workspace holds `runs/<taskrun-name>/batch.json`, `summary.json`,
and isolated per-skill run directories. Detailed outcomes remain in files to
avoid Tekton result limits. The evaluator reads its source from the trusted
artifact produced by `prepare-plugin`. Allocate workspace storage and timeouts
for the full plugin inventory and its bounded timeout retries.

Secrets and ConfigMap names are parameters. The workload kubeconfig is mounted
read-only; workload credentials must already exist in that cluster with native
SDK names. Konflux review, storage, and registry credentials retain their existing
contracts. The optional CA bundle is mounted from `ca-bundle-configmap`.

## Usage

This fragment uses the preparation, build, and tier selection results from the
native per-plugin pipeline. [Reference pipeline](../../pipelines/plugin-component-build/plugin-component-build.yaml)

```yaml
- name: evaluate-skill
  taskRef:
    resolver: bundles
    params:
      - name: name
        value: aeh-skill-eval
      - name: bundle
        value: $(params.evaluation-task-bundle)
      - name: kind
        value: task
  params:
    - name: changed-skills
      value:
        - $(tasks.prepare-plugin.results.SCRIPT_OUTPUT_ARRAY[*])
    - name: submission-revision
      value: $(tasks.clone-repository.results.commit)
    - name: source-artifact
      value: $(tasks.prepare-plugin.results.SCRIPT_ARTIFACT)
    - name: component-manifest
      value: .konflux/package/manifest.json
    - name: tiers
      value: $(tasks.select-evaluation-tiers.results.tiers)
    - name: evaluation-image
      value: $(params.evaluation-image)
    - name: persist
      value: $(params.persist)
    - name: image-url
      value: $(tasks.build-image-index.results.IMAGE_URL)
    - name: image-digest
      value: $(tasks.build-image-index.results.IMAGE_DIGEST)
  workspaces:
    - name: source
      workspace: shared-workspace
```

### PostgreSQL evidence schema v2

With CLI 0.5.1, the batch invocation records the built component image as
`ABEVAL_BUILT_IMAGE_REF=<image-url>@<image-digest>` for every evaluated skill when
those inputs are supplied. This is separate from `aeh-image`, the trial runtime.
The source revision is retained on every skill evaluation. The new PostgreSQL
schema requires a fresh database; existing schema v1 tables are not modified or
migrated. CLI 0.6.0 retains schema v2 and this image binding; select its runner explicitly by digest.
