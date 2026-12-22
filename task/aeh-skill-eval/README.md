# aeh-skill-eval

Version 4.0.0 evaluates an ordered inventory in one `abeval batch` invocation.
Skills run sequentially. `n-concurrent` controls cases within a skill. Separate
PipelineRuns may overlap. An empty inventory is a no-op.

For [rh-sre](../../docs/examples/skills-evaluation-usage.md), use the paired
CLI 0.8 and trial images. The runner packages evidence for OCI and Tekton
Chains. The build reads Compass context separately. A
[publication scenario](../../pipelines/compass-publication/compass-publication.yaml)
can write facts after verification.

When upgrading from Task 3.1.0, remove the evaluator's `compass-secret` and
`compass-token-key`. Set `persist` to an empty string with CLI 0.8. The
post-build publisher receives its own credentials. [Inspect the consuming bundle](../../docs/build-and-update.md#inspect-a-consumers-bundles).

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
attaching OCI evidence. Pin both runtime images by digest. The table lists Task defaults.

For CLI 0.8, override the Pipeline's `persist: postgres` with `persist: ""`.
This disables persistence but leaves the legacy Secret references in place.
If you omit `database-secret` and `s3-secret`, the evaluation step still loads
any matching keys from `ab-eval-db-credentials` and `minio-credentials`.

To keep these credentials out of the step, set both parameters to a nonempty
Secret name reserved for this purpose, such as `unused-evaluation-credentials`.
Verify that no Secret with that name exists in the build namespace and keep
it absent. The references are optional, so the step can start without it.

| Parameter | Default | Purpose |
|---|---|---|
| `changed-skills` | `[]` | Ordered skill identifiers from the prepared plugin inventory. An empty list is a successful no-op. |
| `submission-revision` | `Required` | Evaluated source commit SHA. |
| `source-artifact` | `Required` | Trusted source artifact for the evaluated revision. |
| `evaluation-image` | `Required` | Digest-pinned CLI runner with scanners, model clients and AEH. |
| `component-manifest` | `Disabled` | Trusted-source-relative package manifest for complete plugin evidence. |
| `tiers` | `1` | Evaluation tiers passed directly to the CLI: 1, 2, or 1,2. |
| `n-concurrent` | `1` | Maximum AEH trial cases run concurrently by the CLI. |
| `aeh-image` | `quay.io/ecosystem-appeng/agent-eval-harness:v1.0.2-trial@sha256:374b28704de8562ae2d6130d84d8d33d99db7dfe9680315034b10db5308cc983` | Trial image pullable by the workload cluster; used for Tier 2. |
| `persist` | `Disabled` | Pass an empty string. CLI 0.8 rejects nonempty destinations. |
| `persistence-required` | `true` | Legacy input. CLI 0.8 uses `fail-on-non-success` for the attachment gate. |
| `image-url` | `Disabled` | Built component image repository for OCI report attachment. |
| `image-digest` | `Disabled` | Built component image digest for OCI report attachment. |
| `llm-secret` | `llm-credentials` | Konflux Secret containing api-key for local review and suite-level judging. |
| `llm-api-base` | `Disabled` | OpenAI-compatible review and judge endpoint, normally ending in /v1. |
| `llm-model` | `gemini-2.5-flash` | Submission and optional skill review model. |
| `agent-api-base` | `Disabled` | Agent provider endpoint; for Claude through LiteLLM use the gateway root. |
| `skill-review` | `false` | Enable advisory LLM skill review for every leg. |
| `insecure-ssl` | `false` | Controls evaluation endpoint TLS verification. Keep verification enabled. |
| `submission-review` | `auto` | auto honors submission metadata; also accepts on or off. |
| `continue-on-tier1-failure` | `false` | Run selected trials despite blocking static findings. |
| `aeh-model-override` | `Disabled` | Override submission agent model. |
| `aeh-judge-model-override` | `Disabled` | Override submission judge model. |
| `aeh-kubeconfig-secret` | `agentic-plugins-konflux-sa-kubeconfig` | Konflux Secret containing workload kubeconfig under key kubeconfig. |
| `workload-namespace` | `agentic-plugins-evaluation` | Namespace on the workload cluster. |
| `workload-credentials-secret` | `llm-credentials` | Existing workload Secret with native provider SDK environment keys. |
| `workload-service-account` | `Disabled` | Trial service account; empty uses native AEH defaults. |
| `database-secret` | `ab-eval-db-credentials` | Legacy input. CLI 0.8 has no database writer. |
| `s3-secret` | `minio-credentials` | Legacy input. CLI 0.8 has no S3 writer. |
| `s3-bucket` | `ab-eval-reports` | Legacy input. Unused by this runner. |
| `ca-bundle-configmap` | `trusted-ca-bundle` | Optional Konflux ConfigMap with trusted CA bundle at ca-bundle.crt. |
| `otel-exporter-endpoint` | `Disabled` | Optional OTLP/gRPC collector endpoint. |
| `command-timeout` | `7200` | Timeout in seconds for each external AEH command. |
| `timeout-retries` | `1` | Additional attempts for a timed-out AEH arm; 0-5, never retry verdict failures. |
| `fail-on-non-success` | `true` | Fail after emission when static or required-publication gates fail. |

### Model configuration

The [GitHub push](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/.tekton/rh-sre-push.yaml) uses `llm-model` for GLM
5.3 advisory reviews. Its [CVE control](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/b7ddd5d5e535e6ef3c616bcbed99982212a077f0/submissions/rh-sre/cve-validation/eval-control.yaml)
defines GLM 5.3 and medium effort for the trial and judges. The treatment
inherits those settings. Omit agent and judge overrides to preserve the
[profile settings](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/submission-formats.md#models-and-effort).

## Results and workspaces

| Result | Meaning |
|---|---|
| `TEST_OUTPUT` | Standard Konflux Tier 1 result. |
| `IMAGES_PROCESSED` | Standard pullspec and digest coverage. |
| `PLUGIN_EVALUATION` | Compact component identity, policy scores, and the digest of the full evaluator facts in the OCI report; empty for legacy batches. |
| `TEST_OUTPUT_TIER_A` | Aggregate static result; unrequested tiers are excluded. |
| `TEST_OUTPUT_TIER_B` | Aggregate informational trial result. |
| `TEST_OUTPUT_PUBLICATION` | OCI report attachment status for CLI 0.8. |
| `batch-manifest` | Workspace-relative path to validated `summary.json`. |
| `skill-reports-ARTIFACT_OUTPUTS` | Batch OCI referrer `{uri,digest}`; empty when not requested. |

The `source` workspace holds `runs/<taskrun-name>/batch.json`, `summary.json`,
and isolated per-skill run directories. Detailed outcomes remain in files to
avoid Tekton result limits. The evaluator reads its source from the trusted
artifact produced by `prepare-plugin`. Allocate workspace storage and timeouts
for the full plugin inventory and its bounded timeout retries.

Secrets and ConfigMap names are parameters. The workload kubeconfig is mounted
read-only; workload credentials must already exist in that cluster with native
SDK names. Konflux review and registry credentials retain their existing
contracts. The optional CA bundle is mounted from `ca-bundle-configmap`.

## Usage

This excerpt shows the CLI 0.8 values after overriding the Pipeline default. It uses the preparation, build, and tier selection results from the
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
    - name: aeh-image
      value: $(params.trial-image)
    - name: persist
      value: ''
    - name: image-url
      value: $(tasks.build-image-index.results.IMAGE_URL)
    - name: image-digest
      value: $(tasks.build-image-index.results.IMAGE_DIGEST)
  workspaces:
    - name: source
      workspace: shared-workspace
```
