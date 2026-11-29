# Connect a plugin build to the Task catalog

Start with one registered Component, its approved output repository, a build service account, and the full Git revision to evaluate. Plugin owners can follow the source and tenant setup in the [owner onboarding guide](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/docs/native-plugin-publication.md). This page covers the handoff to the shared Tasks.

## 1. Inspect the actual consumer

Open the PR **and** push PipelineRun. Read `spec.pipelineRef.params` for the Pipeline name, kind and bundle, and `spec.params` for the Task bundles and images. Compare the pinned producer set with the managed team's approved profile. Inspect the definitions as described in [the bundle runbook](build-and-update.md#inspect-a-consumers-bundles).

| Example | Which values belong to this consumer |
|---|---|
| [rh-sre push on the plugin-owner branch](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/.tekton/rh-sre-push.yaml) | At source revision `cd35b9b`, the plugin lives at the source root. Its PR selects Tier 1 with empty persistence. Its push selects `tiers=auto`, `persist=postgres` and sets the Compass publication label. The [optional push scenario](https://gitlab.cee.redhat.com/ai5-marketplace/agentic-plugins/-/blob/per-plugin-componnent/konflux/rh-sre-compass-publication.yaml) requests `compass-publication` for `rh-sre`. |
| [rh-telco push, reference of 2026-11-29](https://github.com/nemerna/ai-sandbox/blob/e40de6604ff565614c183d2e968da3c7c737693d/.tekton/rh-telco-push.yaml) | The source root is `agentic-plugins`, target branch `main`. The push selects `postgres` and carries a post-build Compass publication label. It passes an upstream GitHub `mirror-source` to its pinned Pipeline. Its evaluation settings include the ENMaaS review endpoint and separate agent and judge model selectors. |

At the cited revisions, both examples share the build Pipeline and all five Task bundle pins. For new deployments, the Telco PR and push pin this runtime pair. The pinned evaluator Task remains 4.0.0. [Telco PR](https://github.com/nemerna/ai-sandbox/blob/e40de6604ff565614c183d2e968da3c7c737693d/.tekton/rh-telco-pull_request.yaml) · [Telco push](https://github.com/nemerna/ai-sandbox/blob/e40de6604ff565614c183d2e968da3c7c737693d/.tekton/rh-telco-push.yaml)

| Pipeline input | Full image reference |
|---|---|
| `evaluation-image` | `quay.io/ecosystem-appeng/agent-eval-harness:v5.1-runner@sha256:2ad555cf14f959f160f74b69ea6450c51b161c656814f447025f308d8600e9e5` |
| `trial-image` | `quay.io/ecosystem-appeng/agent-eval-harness:v5.1-trial@sha256:63f467d1d63ad827abe2dd19da59c5af6e4a2af8e9235be6b154bb92dddf2249` |

Use these full image references when proposing a rollout. Supply your own plugin ID, source branch, image repository, secret names, CA, model settings and PaC paths. A push label alone does not demonstrate that a fact-writing scenario is installed. Confirm the destination, installed scenario and permissions with the tenant owner.

## 2. Check the handoffs

| Producer | Input to the next Task |
|---|---|
| `prepare-plugin`, using upstream `run-script-oci-ta` | `SCRIPT_ARTIFACT` contains the source and `.konflux/package/manifest.json`. `SCRIPT_OUTPUT` describes the package and `SCRIPT_OUTPUT_ARRAY` lists every packaged skill. Use the entire array as `changed-skills`. |
| Clone, image build and label selector | Feed the clone commit to `submission-revision`, prepared source to `source-artifact`, built image and digest to `image-url` and `image-digest`, and resolved tiers to `tiers`. The evaluation controller runs in `evaluation-image`. The Pipeline’s `trial-image` selects the Task's `aeh-image` for workload pods. |
| `aeh-skill-eval` | `PLUGIN_EVALUATION` projects identity, coverage and scores. `skill-reports-ARTIFACT_OUTPUTS` identifies the digest-addressed report. Pass them as `evaluation-summary` and `report-artifact` to the verifier. Detailed per-skill files are retained in the report archive. |
| Verifier and Compass collector | Look for `PLUGIN_VERIFICATION` and `COMPASS_CONTEXT` in signed build provenance. The collector needs the catalog read credential and trusted CA. The managed verifier reads the aggregation for this image and revision. |

In the committed 0.2.2 selector, `auto` checks GitLab for a merged MR at the clone SHA and target branch. The Task can fall back to `github-repository` after a successful GitLab lookup finds no matching MR. An explicit Tier 1 PR needs no lookup. The reference consumers resolve the newer 0.3.0 selector. The Telco manifest passes the upstream GitHub URL through `mirror-source`. Inspect that pinned selector before configuring a mirror. The [selector reference](../task/check-pr-label/README.md) lists the inputs for this branch.

## 3. Observe the first run

Using `oc` with build read access, set `KONFLUX_CONTEXT` to your authenticated cluster context, `DEV_NS` to the Component namespace and `PLUGIN_ID` to the Component name. Get the build name, then set `BUILD` to that PipelineRun.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get pipelineruns \
  -l "appstudio.openshift.io/component=$PLUGIN_ID" --sort-by=.metadata.creationTimestamp
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get taskruns \
  -l "tekton.dev/pipelineRun=$BUILD" -L tekton.dev/pipelineTask
```

Expect the PR to evaluate the complete inventory at Tier 1. For a push, compare the selected tiers, persistence results, image digest and optional post-build integrations with the consumer definition. For a missing Tier 2 result, inspect the label lookup for the exact SHA and branch, then check that every selected skill has a valid submission. For a report binding failure, check the prepared inventory, image digest and report referrer on the evaluator and verifier TaskRuns. Hand the successful push Snapshot to the release team. [Release procedure and EC diagnostics](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md)
