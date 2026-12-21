# Build, test and roll out a Task bundle

Use this guide when the evaluator runtime or a catalog Task needs to change. The framework team builds the runner and trial images. A bundle is a versioned package stored in a container registry. This catalog packages one Task definition per bundle. A digest pins the exact contents a build will use. The developer-tenant operator and plugin owner review the selected images and bundles in their PR and push PipelineRuns. The managed team configures the producer digests its Enterprise Contract policies will accept.

## Inspect a consumer's bundles

Start from the plugin repository on the branch Konflux actually builds. Set `PUSH_MANIFEST` to its push PipelineRun path, for example `.tekton/rh-sre-push.yaml`. Use [yq v4](https://github.com/mikefarah/yq), [the Tekton CLI (`tkn`)](https://github.com/tektoncd/cli) with bundle support and credentials with read access to the registry.

```sh
PIPELINE_BUNDLE=$(yq -er '.spec.pipelineRef.params[] | select(.name == "bundle") | .value' "$PUSH_MANIFEST")
EVAL_BUNDLE=$(yq -er '.spec.params[] | select(.name == "evaluation-task-bundle") | .value' "$PUSH_MANIFEST")
tkn bundle list "$PIPELINE_BUNDLE" pipeline plugin-component-build -o yaml
tkn bundle list "$EVAL_BUNDLE" task aeh-skill-eval -o yaml
yq -r '.spec.params[] | select(.name == "evaluation-image" or .name == "trial-image" or .name == "tools-image" or .name == "evidence-image") | [.name, .value] | @tsv' "$PUSH_MANIFEST"
```

Check the embedded Task's version, parameters, steps and results. Repeat for the
PR manifest. The [rh-sre example](onboarding.md#1-connect-pipelines-as-code)
uses `plugin-component-build` 2.0.0, `aeh-skill-eval` 4.0.0, `check-pr-label`
0.4.2, `verify-plugin-evidence` 1.0.0 and `collect-plugin-context` 1.0.0.
The Pipeline maps `trial-image` to `aeh-image`. The [evaluator runbook](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/images.md)
explains how to check the runtime pair.

The [optional Compass publisher](../pipelines/compass-publication/compass-publication.yaml)
uses a separate PipelineRun bundle. If installed, read its `bundle` from the
IntegrationTestScenario's `spec.resolverRef.params`. Inspect that reference with
`tkn bundle list "$PUBLISHER_BUNDLE" -o yaml`. The GitHub example omits this scenario.

## Check the plugin tools image

The [publication-pipeline-tools Component](https://konflux-ui.apps.stone-prod-p02.hjvn.p1.openshiftapps.com/ns/ai5-marketplace-tenant/applications/publication-pipeline-impl/components/publication-pipeline-tools) (internal) builds the [shared image](onboarding.md#choose-the-plugin-tools-image). Changing the image alone does not require rebuilding the Task bundles.

1. Compare the two build parameters printed above for **both** events. Enterprise Contract (EC) checks which images produced the evidence. Have the policy owner confirm `tools-image` in `plugin_tools_images` and `evidence-image` in `plugin_evidence_images`, even when both use the same digest. See the [producer configuration](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/docs/CONSUMER-CONTRACT.md) (internal).
2. Confirm the build service account can pull the image. For publication, check the integration service account separately and inspect `spec.params` → `PUBLISHER_IMAGE` in the [scenario](compass-publication.md). Changing the build files leaves an installed scenario unchanged.
3. Check the PR for successful preparation, `PLUGIN_VERIFICATION` and `COMPASS_CONTEXT`. Check EC feedback on the Snapshot. For an opted-in push, confirm `COMPASS_PUBLICATION` and the skill’s facts in Compass.

## Test a Konflux selector bundle

The [PR build](../.tekton/task-check-pr-label-pull-request.yaml) targets `main`
and watches `task/check-pr-label/` and its own PipelineRun file. The output is
an OCI Tekton Task bundle tagged `on-pr-<revision>`. The PR definition requests
a five-day lifetime. Treat the bundle as temporary. Use the successful
`task-check-pr-label` build's full source SHA and compare its `IMAGE_DIGEST`
with the registry result. A change only to a top-level guide may skip this build.

From the catalog root with the reviewed PR head checked out, run the following
after the build succeeds. It reads Quay and leaves the consumer untouched.

```sh
(
  set -eu
  REVISION=$(git rev-parse HEAD)
  REPO=quay.io/redhat-user-workloads/ai5-marketplace-tenant/task-check-pr-label
  TAG="$REPO:on-pr-$REVISION"
  DIGEST=$(skopeo inspect --format '{{.Digest}}' "docker://$TAG")
  BUNDLE="$TAG@$DIGEST"
  TASK=$(mktemp)
  tkn bundle list "$BUNDLE" task check-pr-label -o yaml > "$TASK"
  yq -er '.metadata.labels["app.kubernetes.io/version"]' "$TASK"
  yq -er '.spec.results[].name' "$TASK"
  echo "$BUNDLE"
)
```

For 0.4.2 expect `has-label`, `should-evaluate` and `tiers` in the definition.
[Only one interface runs](../task/check-pr-label/README.md) for a given input set.
Both verify TLS. Check the namespace's CA bundle before upgrading a generic
caller that uses an internal Git API.

1. Have the policy owner check the exact tag and digest in the applicable
   `trusted_tasks` entries. A previous tag or an identical version string
   does not grant this approval.
2. To test the candidate in rh-sre, change only `label-task-bundle` in
   `.tekton/rh-sre-pull-request.yaml` on the source PR. Keep the push
   definition on the approved stable pin. Check the resolved TaskRun and
   `EVALUATION_TIERS=1`. A passing Tier 1 PR skips the GitHub API lookup.
3. Exercise `auto` in a test run with known merged revisions, with and without
   `evaluate`. Confirm `1,2` and `1` respectively. Check EC feedback separately.
4. Restore the stable PR pin before merging the consumer, or wait for the
   catalog [push to main](../.tekton/task-check-pr-label-push.yaml).
   Read the new push build's `IMAGE_URL` and `IMAGE_DIGEST`, obtain approval
   for that reference and update both consumer files. The merged revision
   and digest can differ from the PR build.

## 1. Request a runtime image when the framework changes

For CLI, scanner or report changes, review `evaluation-image`. For changes
inside workload pods, review `trial-image`. Check both when the shared AEH
patch changes. Ask for each build's source revision, digest-qualified image
and CLI or AEH version. Follow the [framework image procedure](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/images.md).

## 2. Change and test a catalog Task

From the root of the catalog checkout, set `TASK_NAME` to the Task you intend to publish, such as `aeh-skill-eval`, `check-pr-label`, `verify-plugin-evidence` or `collect-plugin-context`. For label selection in the plugin build, verify that the proposed bundle emits `tiers` before changing `label-task-bundle`. Edit `task/<name>/<name>.yaml`, bump `metadata.labels["app.kubernetes.io/version"]` for the change and describe compatibility in the adjacent `CHANGELOG.md` and `README.md`. Update the relevant cases in the Task's `tests/` directory and follow shared CI to run them. The lint and Trusted Artifact checks use `yamllint`, Podman, Bash 5, `jq` and Mike Farah `yq`. [Shared CI task tests](../SHARED-CI.md#task-validation-and-integration-tests)

```sh
make -k yamllint checkton ta-check
python3 hack/versioning.py check --base-ref origin/main
```

For a committed change, use the target branch's pre-change commit in `--base-ref` so the checker sees the difference. Check the test results, lint output, Task checks and version report. Compare failures with the base revision. The `-k` option runs independent Make checks even when lint fails.

When moving from Task 3.1.0 to 4.0.0, drop the evaluator's `compass-secret`
and `compass-token-key` inputs. For CLI 0.8, pass an empty `persist` on
both events. The context collector keeps its own read credential. See the
[evaluator Task reference](../task/aeh-skill-eval/README.md).

## 3. Publish one reviewed Task and verify its digest

Use this manual path only for a separately managed registry. The [Konflux selector build](#test-a-konflux-selector-bundle) already publishes its own bundle.

The catalog publisher reads the YAML currently on disk and pushes immediately. Start from the reviewed revision and use registry credentials with push access, `tkn` 0.31 or newer, Mike Farah `yq` and `skopeo`. Set `TASK_REGISTRY` to your approved registry namespace and `TASK_NAME` to the Task you reviewed. A blank `TASKS` argument selects every Task.

```sh
: "${TASK_REGISTRY:?Set the approved registry namespace}" "${TASK_NAME:?Set one catalog Task name}"
REGISTRY_BASE="$TASK_REGISTRY" make bundles TASKS="$TASK_NAME"
TASK_VERSION=$(yq -er '.metadata.labels["app.kubernetes.io/version"]' "task/$TASK_NAME/$TASK_NAME.yaml")
TASK_TAG="${TASK_REGISTRY}/${TASK_NAME}:${TASK_VERSION}"
TASK_DIGEST=$(skopeo inspect --format '{{.Digest}}' "docker://${TASK_TAG}")
TASK_BUNDLE="${TASK_TAG}@${TASK_DIGEST}"
tkn bundle list "$TASK_BUNDLE" task "$TASK_NAME" -o yaml
```

Expect `Pushed: <registry>/<task>:<version>@sha256:…` and the intended Task name, version and parameter list from the readback. The catalog default registry and semver tags can differ from the tenant registry and commit-style tags in the consumer. Use the full verified reference that the managed team approves. [Publisher script](../hack/build-and-push-bundles.sh)

## 4. Roll out and verify a build

1. Review the old and new digest-qualified references with the managed team.
   Check producer approvals, including `tools_image` and `evidence_image`.
   Keep gateway, review, CA and mirror settings specific to the consumer.
   Follow the [internal runbook](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md) to compare both invocations.
2. For durable releases, update the applicable parameter in both files.
   Use `evaluation-task-bundle`, `label-task-bundle`, `verify-task-bundle` or
   `compass-task-bundle` for the corresponding Task. Keep `prepare-task-bundle`
   independent. An image-only change updates `evaluation-image` or `trial-image`.
   For generic callers, check [status filtering](../task/check-pr-label/README.md#generic-label-check).
3. [Observe the PR and push](onboarding.md#3-test-tier-1-on-a-pull-request). Confirm
   the selected tiers, inventory, `PLUGIN_EVALUATION`, archive receipt,
   `PLUGIN_VERIFICATION` and `COMPASS_CONTEXT`. Review EC feedback for the
   new Snapshot. Check any separately installed publisher's receipt.

| Symptom | Next check |
|---|---|
| Push or readback fails | Verify registry access, registry namespace, Task name and version label. Compare the pushed digest with the pullspec in both consumer manifests. |
| Parameter error or rejected `persist` | Read the pinned Pipeline and Task bundle interfaces. With CLI 0.8, set `persist` to an empty string. Remove legacy evaluator Compass inputs. Confirm an installed post-build scenario and its write credential with the tenant owner. |
| A new runtime or evidence producer is denied by EC | Give the managed team the Snapshot, image digest, actual PR/push producer pins and EC failure. Compare the allowed producer's fields with the signed TaskRun evidence. To roll back, restore the previously accepted immutable references and build a fresh Snapshot. |
