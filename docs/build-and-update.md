# Build, test and roll out a Task bundle

Use this guide when the evaluator runtime or a catalog Task needs to change. The framework team builds the runner and trial images. This catalog packages one Task definition per bundle. The developer-tenant operator and plugin owner review the selected images and bundles in their PR and push PipelineRuns. The managed team configures the producer digests its Enterprise Contract policies will accept.

## Inspect a consumer's bundles

Start from the plugin repository on the branch Konflux actually builds. Set `PUSH_MANIFEST` to its push PipelineRun path, for example `.tekton/rh-sre-push.yaml`. Use Mike Farah `yq`, `tkn` with bundle support and credentials with read access to the registry.

```sh
PIPELINE_BUNDLE=$(yq -er '.spec.pipelineRef.params[] | select(.name == "bundle") | .value' "$PUSH_MANIFEST")
EVAL_BUNDLE=$(yq -er '.spec.params[] | select(.name == "evaluation-task-bundle") | .value' "$PUSH_MANIFEST")
tkn bundle list "$PIPELINE_BUNDLE" pipeline plugin-component-build -o yaml
tkn bundle list "$EVAL_BUNDLE" task aeh-skill-eval -o yaml
yq -r '.spec.params[] | select(.name == "evaluation-image" or .name == "trial-image" or .name == "tools-image" or .name == "evidence-image") | [.name, .value] | @tsv' "$PUSH_MANIFEST"
```

Check the embedded Task's `metadata.labels["app.kubernetes.io/version"]`, parameters, steps and results. Repeat for the PR manifest. The Telco reference resolves `plugin-component-build` 2.0.0, `aeh-skill-eval` 4.0.0, `check-pr-label` 0.3.0, `verify-plugin-evidence` 1.0.0 and `collect-plugin-context` 1.0.0. The Pipeline maps `trial-image` to the evaluator's `aeh-image`. Telco passes v5.1 runner and trial images in both events. [Verified runtime pins](onboarding.md#1-inspect-the-actual-consumer)

The shared build Pipeline and optional Compass publication PipelineRun come from separate bundles. For the `rh-sre` scenario, set `PUBLISHER_BUNDLE` to the full `bundle` in its `spec.resolverRef.params`. Run `tkn bundle list "$PUBLISHER_BUNDLE" -o yaml` to display the `compass-publication` PipelineRun. Keep the enclosing bundle references when updating just one Task. [Reference push scenario](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/konflux/rh-sre-compass-publication.yaml)

## 1. Request a runtime image when the framework changes

For a CLI, scanner or report change, request an `evaluation-image` runner from the framework team. For a change inside workload pods, request a `trial-image`. The team can release either image independently. Ask for the framework source revision, the complete `repository:tag@sha256:…` reference for each changed image, the installed CLI version, and a matching local `abeval` executable for `ABEVAL_TEST_CLI` in step 2. The framework team owns the build, smoke test, registry push and digest readback. [Framework image procedure](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/per-plugin-componnent/Docs/images.md)

## 2. Change and test a catalog Task

From this catalog root on `per-plugin-componnent`, set `TASK_NAME` to `aeh-skill-eval`, `check-pr-label`, `verify-plugin-evidence` or `collect-plugin-context`. Edit `task/<name>/<name>.yaml`, bump `metadata.labels["app.kubernetes.io/version"]` for the change and describe compatibility in the adjacent `CHANGELOG.md` and `README.md`. Update the relevant cases under `tests/`. For the evaluator, install the framework CLI in a compatible environment and set `ABEVAL_TEST_CLI` to its absolute executable path to enable the CLI-backed tests. Use Python 3.11 or newer and install `PyYAML` for the test suite (`python3 -m pip install PyYAML` in a virtual environment). The lint and Trusted Artifact checks also use `yamllint`, Podman, Bash 5, `jq` and Mike Farah `yq`.

```sh
"$ABEVAL_TEST_CLI" --version
ABEVAL_TEST_CLI="$ABEVAL_TEST_CLI" make test
make -k yamllint checkton ta-check
python3 hack/versioning.py check --base-ref per-plugin-componnent
```

For a committed change, use the target branch's pre-change commit in `--base-ref` so the checker sees the difference. Check the test results, lint output, Task checks and version report. At catalog commit `d90e913`, a clean checkout reports 24 yamllint errors, including indentation in `task/verify-plugin-evidence/verify-plugin-evidence.yaml`. Compare your output with the base revision. The `-k` option runs the independent Make checks even when lint fails.

When migrating a 3.1.0 consumer to 4.0.0, remove the evaluator's `compass-secret` and `compass-token-key` inputs and remove `compass` from `persist`. Set up the separate push publication scenario if the consumer needs to write Compass facts. The `collect-plugin-context` Task still uses its own Compass read credential. [Evaluator Task reference](../task/aeh-skill-eval/README.md)

## 3. Publish one reviewed Task and verify its digest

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

1. Give the managed policy team the old and new digest-qualified references, affected consumer, Task version and any input or result changes. Have them verify that the producer profile covers the intended build. Set the producer profile’s `tools_image` for preparation and its `evidence_image` when verification uses a separate image. If the profile omits `evidence_image`, the renderer uses `tools_image` for both. Telco specifies separate digests. Put push-specific gateway, model, CA and mirror settings in `push_evaluation_params` and check the generated PR and push manifests before promotion. [Managed runbook](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md)
2. With the developer-tenant operator and plugin owner, update the corresponding input in both consumer PipelineRuns. Use `evaluation-task-bundle` for `aeh-skill-eval`, `label-task-bundle` for `check-pr-label`, `verify-task-bundle` for `verify-plugin-evidence` or `compass-task-bundle` for `collect-plugin-context`. The upstream preparation Task uses its own `prepare-task-bundle`. An image-only update sets `evaluation-image` or `trial-image` as applicable. Keep the Component identity, SCM settings and credentials scoped to this consumer.
3. Inspect the PR build and then a push build. Check the selected tiers, complete skill inventory, `PLUGIN_EVALUATION` and report reference, `PLUGIN_VERIFICATION`, `COMPASS_CONTEXT` and resulting Snapshot. Confirm EC accepts evidence from the new producer before using the Snapshot for a release. For `rh-sre`, the optional push scenario handles Compass fact publication using the installed scenario, policy and publisher reference. [Observe a build](onboarding.md#3-observe-the-first-run) · [Reference Compass scenario](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/konflux/rh-sre-compass-publication.yaml)

| Symptom | Next check |
|---|---|
| The Python suite reports skipped evaluator integration cases | Set `ABEVAL_TEST_CLI` to a working absolute path, run `"$ABEVAL_TEST_CLI" --version` and repeat `make test`. |
| Push or readback fails | Verify registry access, registry namespace, Task name and version label. Compare the pushed digest with the pullspec in both consumer manifests. |
| Tekton rejects a parameter or `persist=compass` | Read the pinned Pipeline and Task bundle interfaces. For the 4.0.0 evaluator, remove direct Compass persistence and both evaluator token inputs. Confirm an installed post-build scenario and its write credential with the tenant owner. |
| A new runtime or evidence producer is denied by EC | Give the managed team the Snapshot, image digest, actual PR/push producer pins and EC failure. Compare the allowed producer's fields with the signed TaskRun evidence. To roll back, restore the previously accepted immutable references and build a fresh Snapshot. |
