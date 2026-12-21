# Connect a plugin build to the Task catalog

Start with one registered Component, its approved output repository, a build service account, and the full Git revision to evaluate. Plugin owners can follow the source and tenant setup in the [owner onboarding guide](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/native-plugin-publication.md). This page covers the handoff to the shared Tasks.

## 1. Inspect the actual consumer

Open the PR **and** push PipelineRun. Read `spec.pipelineRef.params` for the Pipeline name, kind and bundle, and `spec.params` for the Task bundles and images. Compare the pinned producer set with the managed team's approved profile. Inspect the definitions as described in [the bundle runbook](build-and-update.md#inspect-a-consumers-bundles).

The GitHub rh-sre example targets `main` from the repository root.

| Invocation | What to verify |
|---|---|
| [Pull request](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/.tekton/rh-sre-pull-request.yaml) | `tiers: '1'` skips label lookup. The candidate tag starts with `on-pr-`. |
| [Push](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/.tekton/rh-sre-push.yaml) | `tiers: auto` looks up the merged PR. Add `evaluate` before merge to request both tiers. Reviews use GLM 5.3. The [submission](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/submissions/rh-sre/cve-validation/eval-control.yaml) supplies agent and judge settings. |
| Both events | Pin the Pipeline and Task bundles and the runner, trial, tools and evidence images by digest. Set `persist` to the empty string. The CLI 0.8 runner rejects the Pipeline's `postgres` default. |

Read the [runtime pins](https://github.com/RHEcosystemAppEng/agentic_eval_flow/blob/skill-evaluator/Docs/images.md#read-the-consumer-pins) from the
two files. Supply your own Component identity, image repository, service
account, registry access, CA and Secrets. The build namespace needs model
access for reviews and a workload kubeconfig. Provider credentials for the
agent must exist in the trial namespace. Compass context uses a read Secret.

The [internal renderer](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/konflux/render.py) generates GitLab metadata
and a different PR filename. [Preview the differences](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/docs/CONSUMER-CONTRACT.md)
before onboarding a GitHub source. Keep one PR definition.

## 2. Check the handoffs

| Producer | Input to the next Task |
|---|---|
| `prepare-plugin`, using upstream `run-script-oci-ta` | `SCRIPT_ARTIFACT` contains the source and `.konflux/package/manifest.json`. `SCRIPT_OUTPUT` describes the package and `SCRIPT_OUTPUT_ARRAY` lists every packaged skill. Use the entire array as `changed-skills`. |
| Clone, image build and label selector | Feed the clone commit to `submission-revision`, prepared source to `source-artifact`, built image and digest to `image-url` and `image-digest`, and resolved tiers to `tiers`. The evaluation controller runs in `evaluation-image`. The Pipeline’s `trial-image` selects the Task's `aeh-image` for workload pods. |
| `aeh-skill-eval` | `PLUGIN_EVALUATION` projects identity, coverage and scores. `skill-reports-ARTIFACT_OUTPUTS` identifies the digest-addressed report. Pass them as `evaluation-summary` and `report-artifact` to the verifier. Detailed per-skill files are retained in the report archive. |
| Verifier and Compass collector | Look for `PLUGIN_VERIFICATION` and `COMPASS_CONTEXT` in signed build provenance. The collector needs the catalog read credential and trusted CA. The managed verifier reads the aggregation for this image and revision. |

The pinned 0.4.2 selector supports both plugin tier selection and a generic label check. Follow the [selector
walkthrough](examples/skills-evaluation-usage.md#check-the-selector) and
[verify the bundle](build-and-update.md#test-a-konflux-selector-bundle)
before changing the digest. Keep the Pipeline's mapping to Task `source-url`.

The build reads Compass context and records evidence. Writing facts requires a
separate [publisher](../pipelines/compass-publication/compass-publication.yaml)
and an opted-in push. This GitHub example ships neither the scenario nor its label.
For an enabled deployment, [check the publisher’s TaskRun](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md#confirm-compass-publication)
and [trace one skill’s facts](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/evaluation-pipelines.md#how-do-my-facts-reach-compass).

## 3. Observe the first run

Using `oc` with build read access, set `KONFLUX_CONTEXT` to your authenticated cluster context, `DEV_NS` to the Component namespace and `PLUGIN_ID` to the Component name. Get the build name, then set `BUILD` to that PipelineRun.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get pipelineruns \
  -l "appstudio.openshift.io/component=$PLUGIN_ID" --sort-by=.metadata.creationTimestamp
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get taskruns \
  -l "tekton.dev/pipelineRun=$BUILD" -L tekton.dev/pipelineTask
```

Expect the PR to evaluate the complete inventory at Tier 1. For a push, compare the selected tiers, OCI receipt, image digest and optional post-build integrations with the consumer definition. For a missing Tier 2 result, inspect the label lookup for the exact SHA and branch, then check that every selected skill has a valid submission. For a report binding failure, check the prepared inventory, image digest and report referrer on the evaluator and verifier TaskRuns. Confirm Chains provenance and EC results before handing the push Snapshot to the release team. [Inspect a report](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/evaluation-pipelines.md). [Release procedure and EC diagnostics](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md)
