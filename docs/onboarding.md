# From an existing plugin to a Konflux evaluation

Already registered in Compass? Start here. Compass identifies the skills. Konflux needs its own record of the source repository and the image it builds. This walkthrough uses one GitHub plugin at the repository root, a target branch of `main` and evaluator CLI 0.8. The [rh-sre files](examples/skills-evaluation-usage.md) are a working reference.

| Milestone | What proves it worked |
|---|---|
| [0. Register the plugin](#0-create-the-application-and-component) | An Application, Component, image destination and Git event registration |
| [1. Connect Pipelines as Code](#1-connect-pipelines-as-code) | One matching PR definition and one push definition |
| [2. Prepare build access](#2-prepare-build-access) | The build can clone, pull, push, store files and read Compass |
| [3. Test Tier 1](#3-test-tier-1-on-a-pull-request) | All packaged skills appear in the PR results |
| [4. Set up models and OpenShift](#4-configure-models-and-trial-pods) | The build can start trial pods and both environments have model access |
| [5. Request both tiers](#5-request-a-full-evaluation) | The merge push reports `1,2` and contains case results |
| [6. Publish facts to Compass](#6-add-compass-publication) | The optional publisher confirms accepted facts |

You can set up step 6 before merging the PR in step 5 if you want that push to publish facts. No marketplace release is needed.

## 0. Create the Application and Component

An **Application** groups related plugins. A **Component** tells Konflux where to find one plugin. An **ImageRepository** provides the registry destination for its candidate images. Several Components can share a Git repository and Application.

**Plugin owner.** Give the tenant operator the Git URL, target branch, source directory, plugin ID, version, intended markets and skill inventory. Check the [source layout and catalog metadata](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/native-plugin-publication.md#onboard-another-plugin). The examples expect `containers/plugin/Containerfile`, `<plugin>/skills/` and `submissions/<plugin>/` under the source root.

**Tenant operator.** Confirm access to the developer namespace, build pipelines and the approved build and policy configuration. Reuse the team’s Application if present. Follow the official [Application guide](https://konflux-ci.dev/docs/building/creating/) and the appropriate provider instructions.

- **GitHub** — Install the tenant’s [Konflux GitHub App](https://konflux-ci.dev/docs/building/creating-github/) on the repository or ask its administrator. Use the manifest below to supply custom build files.
- **GitLab** — [Set up the GitLab source control Secret](https://konflux-ci.dev/docs/building/creating-gitlab/) and follow the [internal tenant runbook](https://gitlab.cee.redhat.com/ai5-marketplace/plugin-pipeline/-/blob/per-plugin-componnent/RUNBOOK.md#onboard-your-plugin) to render the Component, ImageRepository and build definitions. Skip the GitHub template. Continue at step 1 to review the rendered files.

### GitHub example

Save [github-plugin.yaml](examples/github-plugin.yaml) locally. Replace `example-app`, `example-plugin`, the Git URL and branch with your values. The YAML uses `example-plugin` for both the plugin directory and Component name. Keep the same ID in both places. Remove the Application document if reusing an existing one. If your team manages these objects through GitOps, submit the edited manifests through that process.

The annotation `build.appstudio.openshift.io/request: configure-pac-no-mr` asks Konflux to register **Pipelines as Code (PaC)** without opening a default setup PR. PaC listens for Git events and starts matching builds from files in `.tekton/`. You supply those files in step 1.

Run the following from the folder holding your edited file. Use the OpenShift CLI (`oc`) and replace the sample values throughout this guide. The explicit context keeps each command on the intended cluster.

```sh
KONFLUX_CONTEXT=example-konflux
DEV_NS=example-tenant
APP=example-app
PLUGIN_ID=example-plugin
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" apply --dry-run=server -f github-plugin.yaml
```

After reviewing the preview, the tenant operator can apply it and inspect the resources.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" apply -f github-plugin.yaml
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get application "$APP"
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get component "$PLUGIN_ID" -o yaml
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get repositories.pipelinesascode.tekton.dev
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get serviceaccount "build-pipeline-$PLUGIN_ID"
```

> **Image repository:** Check the Component’s image destination before creating a repository. If it is already set, use that repository in step 1. If it stays empty, follow [Konflux’s ImageRepository instructions](https://konflux-ci.dev/docs/building/creating-github/). If your instance has no image controller, [configure your own registry and credentials](https://konflux-ci.dev/docs/building/creating/#using-different-from-default-image-repository) and set `spec.containerImage`.

If a new Application must already exist for your tenant’s Component validation, ask the operator to create the Application first, then preview the remaining documents. Wait for the Component to show the intended Git source and image destination. Confirm a PaC Repository matches the source URL and the build account exists. Reuse the repository registration when several plugins share one source. If provisioning stalls, inspect Component conditions and namespace events with the operator before creating additional resources.

## 1. Connect Pipelines as Code

Each **PipelineRun** describes one execution of the shared build pipeline. A **TaskRun** records one task in that build. In the plugin repository, use the two linked files below as templates. Keep the bundle and image digests approved by your operator. [Inspect a bundle](build-and-update.md#inspect-a-consumers-bundles) to check what will run.

| Invocation | What to verify |
|---|---|
| [Pull request](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/.tekton/rh-sre-pull-request.yaml) | `tiers: '1'` skips label lookup. The candidate tag starts with `on-pr-`. |
| [Push](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/.tekton/rh-sre-push.yaml) | `tiers: auto` looks up the merged PR. Add `evaluate` before merge to request both tiers. Reviews use GLM 5.3. The [submission](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/9d7589a95411f2931d15bf75d20d027545c014ca/submissions/rh-sre/cve-validation/eval-control.yaml) supplies agent and judge settings. |
| Both events | Pin the Pipeline and Task bundles and the runner, trial and [shared tools image](#choose-the-plugin-tools-image) by digest. Set `persist` to the empty string. The CLI 0.8 runner rejects the Pipeline's `postgres` default. |

### Choose the plugin tools image

The linked rh-sre files use two older images. For a new setup, use the following **single image** if your tenant approves it. In both files, replace the existing `tools-image` and `evidence-image` entries under `spec.params`. Keep the other entries.

```yaml
- name: tools-image
  value: quay.io/redhat-user-workloads/ai5-marketplace-tenant/publication-pipeline-tools@sha256:3b6764791e78a29970a62ff3e00aa3e9952a9489163462f2dc7d943cee74d312
- name: evidence-image
  value: quay.io/redhat-user-workloads/ai5-marketplace-tenant/publication-pipeline-tools@sha256:3b6764791e78a29970a62ff3e00aa3e9952a9489163462f2dc7d943cee74d312
```

| Where | Parameter | What runs |
|---|---|---|
| PR and push | `tools-image` | `prepare-plugin` assembles the plugin package and lists the skills to evaluate. |
| PR and push | `evidence-image` | `verify-build` checks the candidate against its report. `collect-compass` reads catalog and SoundCheck data. |
| [Optional Compass scenario](compass-publication.md) | `PUBLISHER_IMAGE` | After a push, `publish-compass` uses the signed evidence and matching report to write facts. Only this scenario needs the write token. |

Keep `evaluation-image` for the evaluator and `trial-image` for the agent pods. Keep `output-image` pointed at your plugin’s own repository.

**Before switching an existing build**, ask the tenant operator to [check approval for both build roles](build-and-update.md#check-the-plugin-tools-image). If your tenant requires different images, keep its approved values. The shared image passed a local test with synthetic results and a mock Compass server. Verify your tenant’s access and policy with the [Tier 1 PR](#3-test-tier-1-on-a-pull-request) and [check publication after a push](compass-publication.md).

### Adapt both files before opening the PR

1. Put the files in `.tekton/<plugin>-pull-request.yaml` and `.tekton/<plugin>-push.yaml` at the Git root. Give each a distinct `metadata.name`. Replace the namespace, Application and Component labels, repository annotation, `plugin-id` and `taskRunTemplate.serviceAccountName`. Preserve PaC substitutions such as `{{revision}}`, `{{source_url}}` and `{{ git_auth_secret }}`.
2. In each `pipelinesascode.tekton.dev/on-cel-expression`, check the event, target branch and watched paths. Include the plugin, its submissions, both actual PipelineRun filenames and relevant shared inputs. Match `target-branch` to the destination branch. For nested sources prefix watched source paths with the subdirectory and set `source-subdir` accordingly. Keep `.tekton/` at the Git root.
3. Use the provisioned image repository in `output-image`. Keep `:on-pr-{{revision}}` for PRs and `:{{revision}}` for pushes. Check the source-relative `dockerfile`, the shared workspace and the [parameter contract](../pipelines/plugin-component-build/plugin-component-build.yaml).
4. For a first static PR set `tiers: '1'`, `skill-review: 'false'` and `submission-review: 'off'` where the submission policy allows. Use `persist: ''` in both files. For the push use `tiers: auto`. If reviews are enabled on push, finish step 4 before merging even an unlabeled PR.
5. For GitLab, review the rendered GitLab URL, encoded project path, token reference and CA. Its renderer uses `-pull_request.yaml`. Keep one PR definition with matching filters. Set `mirror-source` only if requests merge upstream and the mirrored SHA and branch match.

## 2. Prepare build access

The **build namespace** is where Konflux runs the evaluator. The **workload namespace** in step 4 is where the agent works on a test case. Use your tenant’s credential manager for Secrets. A ConfigMap holds non-secret configuration such as trusted certificate authorities (CAs). Keep credentials and kubeconfig contents out of Git and logs.

### Build access for Tier 1

| Resource in the developer namespace | How the Pipeline uses it |
|---|---|
| PaC Repository, Git app or provider Secret | PaC supplies the clone Secret through the `git-auth` workspace. An API token for label lookup is a separate setting. |
| Build service account and registry credentials | Pull approved bundles and runtime images, push candidate images, attach and retrieve reports. Confirm the image repository matches `output-image`. |
| Storage | The rh-sre `shared-workspace` requests a 5 GiB ReadWriteOnce claim. Check the storage class and quota. |
| `compass-secret` with key `COMPASS_STAGE_TOKEN` | The [context collector](../task/collect-plugin-context/collect-plugin-context.yaml) reads catalog and SoundCheck data from `compass-url`. Confirm the exact skill entities exist there. Set `soundcheck-checks` to the JSON requested by your policy owner. |
| `ca-bundle-configmap` with key `ca-bundle.crt` | The rh-sre files select `trusted-ca`. The context collector requires the mounted bundle. Confirm it trusts Compass and the evaluator endpoints. |
| Git provider access for `tiers: auto` | Selector 0.4.2 uses `github-pr-read-token` key `token` for authenticated GitHub lookup. Public repositories can use anonymous lookup subject to limits. GitLab uses `gitlab-token-secret` key `password`. The selector takes its API trust from `gitlab-ca-bundle-configmap` (default `trusted-ca`). |

For a quick access check, have the operator verify that the named objects exist in the build namespace. Set the names to match your PipelineRuns. This prints resource names only.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get configmap trusted-ca -o name
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get secret plugin-pipeline-compass-sec -o name
```

The [selector](../task/check-pr-label/README.md#plugin-evaluation-tiers) uses the Pipeline’s `git-url` as Task `source-url`. The PR build skips label lookup. A GitHub build needs no GitLab token. Keep the example’s unused GitLab reference unbound. CLI 0.8 needs no database or S3 credentials. Review-enabled runs also need the build model Secret in step 4. Keep model and workload credentials out of untrusted PR runs. The evaluator Task can mount its default Secrets even when the selected tiers do not use them. For static PRs, use unbound Secret names for `llm-secret` and `aeh-kubeconfig-secret` when those credentials are unnecessary.

## 3. Test Tier 1 on a pull request

Open a PR targeting the configured branch with a change to a watched path. A top-level docs change alone does not trigger the example. If PaC awaits authorization, ask an authorized reviewer to review the change and approve the test. Check the PR status or list the Component’s builds.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get pipelineruns \
  -l "appstudio.openshift.io/component=$PLUGIN_ID" --sort-by=.metadata.creationTimestamp
```

Set `BUILD` to the PipelineRun name for the PR revision, for example `BUILD=example-plugin-on-pull-request-abcde`. Use [jq](https://jqlang.org/) to print the tier results. Repeat this check with the **push** name after merging.

```sh
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get pipelinerun "$BUILD" -o json |
  jq '{status:.status.conditions[0].reason, results:[.status.results[]? |
    select(.name | startswith("TEST_OUTPUT") or . == "EVALUATION_TIERS" or . == "CHAINS-GIT_COMMIT")]}'
oc --context="$KONFLUX_CONTEXT" -n "$DEV_NS" get taskruns \
  -l "tekton.dev/pipelineRun=$BUILD" -L tekton.dev/pipelineTask
```

Expect `EVALUATION_TIERS=1`, a passing `TEST_OUTPUT_TIER_A` and `TEST_OUTPUT_TIER_B` marked `SKIPPED`. Check every packaged skill is present. If no run appears, check the Git App or webhook, PaC Repository URL, PR permissions, target branch and changed paths. If a TaskRun fails, inspect its logs in Konflux and use the [handoff reference](#reference-for-diagnosing-a-failed-handoff) below. Keep the PR open while preparing the push.

## 4. Configure models and trial pods

Use [the model and OpenShift checklist](workload-setup.md) before requesting trials. Confirm the workload identity can start pods, the trial service account can pull the image, and model access works from both environments. [Prepare one submission per skill](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/tier-2-pairwise.md) and validate each profile. The build selects the entire packaged inventory.

## 5. Request a full evaluation

1. Confirm the PR includes a watched change, the push definition has `tiers: auto` and the destination branch matches. Commit any new submissions and push configuration before the final PR check.
2. Add the exact `evaluate` label **before merge**. Ask a maintainer to create or apply it if needed. The PR still runs Tier 1. If you also want Compass facts for this push, [install the scenario](#6-add-compass-publication) first.
3. Merge and find the push build for the merge SHA. The selector looks up the merged PR or MR for that repository, branch and commit. A successful lookup without a labeled match selects Tier 1. An API error fails the Task.
4. Repeat the [result checks](#3-test-tier-1-on-a-pull-request). Look for `EVALUATION_TIERS=1,2`, then read `TEST_OUTPUT_TIER_B` separately. `TEST_OUTPUT` reflects Tier 1. A blocking static failure can prevent trials from starting.
5. [Retrieve the attached report](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/evaluation-pipelines.md#retrieve-the-reports). Compare the SHA and skill list, inspect case errors and coverage, then [interpret the scores](https://github.com/RHEcosystemAppEng/agentic-plugins/blob/konflux-p02/docs/tier-2-pairwise.md#interpret-the-scores). For pairwise tests, check both arms and the comparison.

## 6. Add Compass publication

Follow [Install the Compass publication scenario](compass-publication.md). The build reads catalog information. Writing facts requires a separate IntegrationTestScenario and an opt-in label on the push build. The GitHub rh-sre reference leaves both out.

## Reference for diagnosing a failed handoff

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
